"""音楽ファイル → 楽器（ドラム・ベース・ボーカル・その他）に分離 → 楽譜化。

分離には HT-Demucs（ONNX 版, MIT ライセンス）を使う。モデルは初回だけダウンロードする。
"""
from __future__ import annotations

import urllib.request
from pathlib import Path

import numpy as np

from ..config import user_dir
from . import transcribe as T
from .model import Note, Track

MODEL_NAME = "htdemucs.onnx"
MODEL_URLS = [
    "https://huggingface.co/adowu/htdemucs-onnx/resolve/main/htdemucs.onnx",
]
MODEL_MB = 316
SR = 44100
SEG = 343980            # モデルが受け取る長さ（約7.8秒）
STEMS = ["drums", "bass", "other", "vocals"]
STEM_JA = {"drums": "ドラム", "bass": "ベース", "other": "その他の楽器", "vocals": "ボーカル"}


def model_path() -> Path:
    d = user_dir() / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d / MODEL_NAME


def has_model() -> bool:
    p = model_path()
    return p.is_file() and p.stat().st_size > 10_000_000


def download_model(progress=None, cancel=None, urls=None):
    """models フォルダへダウンロード（途中で止めても壊れない）。"""
    dst = model_path()
    err = ""
    for url in (urls or MODEL_URLS):
        tmp = dst.with_suffix(".part")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "MusicDesigner"})
            with urllib.request.urlopen(req, timeout=30) as r, open(tmp, "wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                got = 0
                while True:
                    b = r.read(1 << 20)
                    if not b:
                        break
                    f.write(b)
                    got += len(b)
                    if progress and total:
                        progress(got / total)
                    if cancel is not None and cancel.is_set():
                        raise InterruptedError()
            tmp.replace(dst)
            return str(dst)
        except InterruptedError:
            tmp.unlink(missing_ok=True)
            raise
        except Exception as e:
            err = str(e)
            tmp.unlink(missing_ok=True)
    raise RuntimeError(f"モデルをダウンロードできませんでした（{err}）。ネットワークをご確認ください。")


def load_stereo(path: str) -> np.ndarray:
    import soundfile as sf
    x, sr = sf.read(path, dtype="float32", always_2d=True)
    if x.shape[1] == 1:
        x = np.repeat(x, 2, axis=1)
    x = x[:, :2]
    if sr != SR:
        from math import gcd
        from scipy.signal import resample_poly
        g = gcd(sr, SR)
        x = resample_poly(x, SR // g, sr // g, axis=0).astype(np.float32)
    return x.T.copy()          # (2, n)


def _session(path: str | None = None):
    import onnxruntime as ort
    so = ort.SessionOptions()
    so.log_severity_level = 3
    return ort.InferenceSession(path or str(model_path()), so, providers=["CPUExecutionProvider"])


def separate(x: np.ndarray, sess, progress=None, cancel=None) -> np.ndarray:
    """x: (2, n) @44.1k → (4, 2, n)。重ね合わせ（オーバーラップ）をつないで継ぎ目を消す。"""
    n = x.shape[1]
    ref = x.mean(axis=0)
    mean, std = float(ref.mean()), float(ref.std()) + 1e-8
    xn = (x - mean) / std
    step = int(SEG * 0.75)
    win = np.minimum(np.arange(1, SEG + 1), np.arange(SEG, 0, -1)).astype(np.float32)
    win = np.minimum(win / (SEG * 0.125), 1.0)         # 端だけゆるやかに
    out = np.zeros((4, 2, n), np.float32)
    wsum = np.zeros(n, np.float32)
    starts = list(range(0, max(1, n - SEG + step), step))
    name = sess.get_inputs()[0].name
    for k, s in enumerate(starts):
        if cancel is not None and cancel.is_set():
            raise InterruptedError()
        seg = xn[:, s:s + SEG]
        m = seg.shape[1]
        if m < SEG:
            seg = np.pad(seg, ((0, 0), (0, SEG - m)))
        y = sess.run(None, {name: seg[None].astype(np.float32)})[0][0]      # (4,2,SEG)
        w = win[:m].copy()
        if s == 0:
            w[:SEG // 8] = 1.0
        out[:, :, s:s + m] += y[:, :, :m] * w
        wsum[s:s + m] += w
        if progress:
            progress((k + 1) / len(starts) * 0.7)
    out /= np.maximum(wsum, 1e-6)
    return out * std + mean


# ---------------- ドラム ----------------
def drum_notes(x: np.ndarray, sr: int = SR) -> list[tuple[float, float, int, int]]:
    """キック(36)・スネア(38)・ハイハット(42)を、帯域ごとの音の立ち上がりから拾う。"""
    from scipy.signal import stft
    f, t, Z = stft(x, sr, nperseg=1024, noverlap=1024 - 512)
    mag = np.abs(Z)
    bands = {36: (30, 150), 38: (150, 2500), 42: (6000, 16000)}
    res = []
    fps = sr / 512
    for pitch, (lo, hi) in bands.items():
        sel = (f >= lo) & (f < hi)
        e = np.log1p(mag[sel].sum(axis=0) * 5)
        flux = np.maximum(np.diff(e, prepend=e[0]), 0)
        if flux.max() <= 0:
            continue
        thr = max(flux.max() * 0.35, np.median(flux) * 4)
        last = -10
        gap = int(0.08 * fps)
        for i in range(1, len(flux) - 1):
            if flux[i] >= thr and flux[i] >= flux[i - 1] and flux[i] >= flux[i + 1] and i - last > gap:
                if pitch == 38 and _is_kick_only(mag, f, i):
                    continue
                res.append((float(t[i]), 0.1, pitch, int(np.clip(60 + 60 * flux[i] / flux.max(), 50, 120))))
                last = i
    res.sort()
    return res


def _is_kick_only(mag, f, i) -> bool:
    mid = mag[(f >= 1000) & (f < 5000), i].sum()
    low = mag[(f >= 30) & (f < 150), i].sum()
    return mid < low * 0.15


# ---------------- 全体 ----------------
STEM_TRACK = {
    "vocals": ("ボーカル", 52, False),
    "bass": ("ベース", 33, False),
    "other": ("その他（ピアノ）", 0, False),
    "drums": ("ドラム", 0, True),
}


def stems_to_tracks(stems: np.ndarray, which: list[str], tempo: float | None, grid: float = 0.5,
                    progress=None) -> tuple[list[Track], int]:
    """分離結果 → トラック。テンポは None ならドラム・ボーカルから推定。"""
    raws: dict[str, list] = {}
    mono = {k: T.resample(stems[STEMS.index(k)].mean(axis=0), SR) for k in which}
    for k, x in mono.items():
        pk = float(np.abs(x).max())
        if pk < 1e-4:
            raws[k] = []
            continue
        x = x / pk
        if k == "vocals":
            raws[k] = T.mono_notes(x)
        elif k == "bass":
            raws[k] = T.mono_notes(x, fmin=35.0, fmax=400.0)
        elif k == "other":
            raws[k] = T.poly_notes(x)
        else:
            raws[k] = drum_notes(x, T.SR)
        if progress:
            progress(0.7 + 0.3 * (len(raws) / len(which)))
    if tempo:
        bpm = int(tempo)
    else:
        src = raws.get("drums") or raws.get("vocals") or next((v for v in raws.values() if v), [])
        bpm = T.estimate_tempo([r[0] for r in src]) if src else 120
    tracks = []
    for k in which:
        raw = raws.get(k) or []
        if not raw:
            continue
        name, prog, drum = STEM_TRACK[k]
        notes = T.to_notes(raw, bpm, grid if not drum else 0.25, offset_first=False)
        if k in ("vocals", "bass"):
            notes = T.trim_overlaps(notes)
        if drum:
            notes = [Note(n.start, 0.25, n.pitch, n.velocity) for n in notes]
        tr = Track(name=name, program=prog, drum=drum)
        tr.notes = notes
        tracks.append(tr)
    return tracks, bpm


def run(path: str, which: list[str], tempo: float | None, grid: float, progress=None, cancel=None,
        session=None):
    if session is None and not has_model():
        raise RuntimeError("分離モデルがありません。先にダウンロードしてください。")
    x = load_stereo(path)
    if x.shape[1] < SR:
        raise RuntimeError("音声が短すぎます。")
    if x.shape[1] > SR * 60 * 8:
        raise RuntimeError("8分より長い曲は分けてから読み込んでください。")
    sess = session or _session()
    stems = separate(x, sess, progress, cancel)
    return stems_to_tracks(stems, which, tempo, grid, progress)
