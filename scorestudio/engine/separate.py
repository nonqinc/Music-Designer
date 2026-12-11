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

MODEL_NAME = "htdemucs_6s.onnx"          # 6 パート版（ギター・ピアノも分ける）
MODEL_URLS = [
    "https://huggingface.co/adowu/htdemucs-6s-onnx/resolve/main/htdemucs_6s.onnx",
    "https://huggingface.co/StemSplitio/htdemucs-6s-onnx/resolve/main/htdemucs_6s.onnx",
]
MODEL_MB = 258
SR = 44100
SEG = 343980            # モデルが受け取る長さ（約7.8秒）
STEMS = ["drums", "bass", "other", "vocals", "guitar", "piano"]
STEM_JA = {"vocals": "ボーカル", "guitar": "ギター", "piano": "ピアノ・鍵盤", "bass": "ベース",
           "other": "その他（弦・管など）", "drums": "ドラム"}


OLD_MODEL = "htdemucs.onnx"               # 以前の 4 パート版（あればそのまま使える）


def _models_dir() -> Path:
    d = user_dir() / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d


def model_path() -> Path:
    return _models_dir() / MODEL_NAME


def _ok(p: Path) -> bool:
    return p.is_file() and p.stat().st_size > 10_000_000


def has_new_model() -> bool:
    return _ok(model_path())


def has_model() -> bool:
    return has_new_model() or _ok(_models_dir() / OLD_MODEL)


def active_model() -> Path:
    return model_path() if has_new_model() else _models_dir() / OLD_MODEL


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
    return ort.InferenceSession(path or str(active_model()), so, providers=["CPUExecutionProvider"])


def separate(x: np.ndarray, sess, progress=None, cancel=None) -> np.ndarray:
    """x: (2, n) @44.1k → (4, 2, n)。重ね合わせ（オーバーラップ）をつないで継ぎ目を消す。"""
    n = x.shape[1]
    ref = x.mean(axis=0)
    mean, std = float(ref.mean()), float(ref.std()) + 1e-8
    xn = (x - mean) / std
    step = int(SEG * 0.75)
    win = np.minimum(np.arange(1, SEG + 1), np.arange(SEG, 0, -1)).astype(np.float32)
    win = np.minimum(win / (SEG * 0.125), 1.0)         # 端だけゆるやかに
    out = None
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
        y = sess.run(None, {name: seg[None].astype(np.float32)})[0][0]      # (パート数,2,SEG)
        if out is None:
            out = np.zeros((y.shape[0], 2, n), np.float32)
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


# ---------------- 音色から楽器を推定 ----------------
CANDIDATES = {
    "guitar": [24, 25, 26, 27, 28, 29, 30],
    "piano": [0, 1, 2, 4, 5, 6, 16, 17, 19],
    "bass": [32, 33, 34, 35, 36, 38, 39],
    "vocals": [52, 53, 54, 85],
    "other": [40, 41, 42, 48, 49, 50, 56, 57, 60, 61, 65, 66, 68, 71, 73, 80, 81, 88, 89, 11, 46, 21],
}


def _mel_fb(sr: int, n_fft: int, n_mels: int = 48) -> np.ndarray:
    hz2mel = lambda h: 2595 * np.log10(1 + h / 700)
    mel2hz = lambda m: 700 * (10 ** (m / 2595) - 1)
    pts = mel2hz(np.linspace(hz2mel(40), hz2mel(min(11000, sr / 2)), n_mels + 2))
    bins = np.floor((n_fft + 1) * pts / sr).astype(int)
    fb = np.zeros((n_mels, n_fft // 2 + 1))
    for i in range(n_mels):
        a, b, c = bins[i], bins[i + 1], bins[i + 2]
        for k in range(a, b):
            fb[i, k] = (k - a) / max(1, b - a)
        for k in range(b, c):
            fb[i, k] = (c - k) / max(1, c - b)
    return fb


_FB: dict = {}


def _logmel(x: np.ndarray, sr: int = T.SR) -> np.ndarray:
    from scipy.signal import stft
    n_fft = 1024
    if sr not in _FB:
        _FB[sr] = _mel_fb(sr, n_fft)
    _, _, Z = stft(x, sr, nperseg=n_fft, noverlap=n_fft - 256)
    m = _FB[sr] @ (np.abs(Z) ** 2)
    return np.log(m + 1e-8)


def _feature_dist(a: np.ndarray, b: np.ndarray) -> float:
    """同じ音符を鳴らした 2 つの音の、音色の違い（時間ごとのスペクトルの形を比べる）。"""
    n = min(a.shape[1], b.shape[1])
    a, b = a[:, :n], b[:, :n]
    ea, eb = a.max(axis=0), b.max(axis=0)
    loud = (ea > ea.max() - 6) & (eb > eb.max() - 8)
    if loud.sum() < 5:
        loud = ea > ea.max() - 9
    a = a[:, loud] - a[:, loud].mean(axis=0, keepdims=True)
    b = b[:, loud] - b[:, loud].mean(axis=0, keepdims=True)
    shape = float(np.mean((a - b) ** 2))
    # ざらつき（歪み・息の音）：スペクトルの平らさの差
    fa = float(np.mean(a.std(axis=0)))
    fb = float(np.mean(b.std(axis=0)))
    shape += 2.0 * (fa - fb) ** 2
    # 音量の時間変化（減衰のしかた）
    la = np.log(np.exp(_cl(ea)).sum() + 1e-9)
    env_a, env_b = ea - ea.max(), eb - eb.max()
    env = float(np.mean((np.clip(env_a, -30, 0) - np.clip(env_b, -30, 0)) ** 2))
    return shape + 0.05 * env


def _cl(x):
    return np.clip(x, -50, 50)


def envelope_feats(x: np.ndarray, sr: int = T.SR) -> tuple[float, float] | None:
    """音声そのものから (立ち上がりの速さ[秒], 0.3 秒後に残る音の割合) を測る。音符の検出結果に頼らない。"""
    hop = 256
    n = len(x) // hop
    if n < 8:
        return None
    rms = np.sqrt((x[: n * hop].reshape(n, hop) ** 2).mean(axis=1)) + 1e-9
    db = 20 * np.log10(rms)
    fps = sr / hop
    flux = np.maximum(np.diff(db, prepend=db[0]), 0)
    thr = max(3.0, np.percentile(flux, 95))
    ons, last = [], -999
    for i in range(1, n - 1):
        if flux[i] >= thr and flux[i] >= flux[i - 1] and flux[i] >= flux[i + 1] and i - last > 0.15 * fps \
                and db[i] > db.max() - 30:
            ons.append(i)
            last = i
    att, sus = [], []
    for k, i in enumerate(ons):
        nxt = ons[k + 1] if k + 1 < len(ons) else n
        if (nxt - i) / fps < 0.45:
            continue
        w = rms[i:i + int(0.3 * fps)]
        if not len(w):
            continue
        pk = int(np.argmax(w))
        att.append(pk / fps)
        b = rms[i + pk + int(0.25 * fps): i + pk + int(0.35 * fps)]
        if len(b):
            sus.append(float(min(1.2, b.mean() / w[pk])))
    if not sus:
        return None
    return float(np.median(att)), float(np.median(sus))


_ENV_CACHE: dict = {}


def _cand_env(prog: int, pitch: int, sf2: str, sr: int):
    from .render import render_song
    from .model import Song
    key = (prog, pitch, sf2, sr)
    if key not in _ENV_CACHE:
        sg = Song(tempo=60.0)
        tr = Track(program=prog, reverb=0.0, volume=1.0)
        tr.notes = [Note(i * 1.0, 0.95, pitch + (0, 2, 4, 5)[i], 96) for i in range(4)]
        sg.tracks = [tr]
        y = render_song(sg, sf2, sr, normalize=False).mean(axis=1)
        _ENV_CACHE[key] = envelope_feats(y / (np.abs(y).max() + 1e-9), sr)
    return _ENV_CACHE[key]


def _ltas(m: np.ndarray) -> np.ndarray:
    """よく鳴っている部分のスペクトルの形の平均（音色の目安）。"""
    e = m.max(axis=0)
    loud = e > e.max() - 12
    v = m[:, loud] - m[:, loud].mean(axis=0, keepdims=True)
    return v.mean(axis=1)


def match_instrument(stem: str, x: np.ndarray, raw: list, sf2: str, sr: int = T.SR,
                     max_sec: float = 20.0) -> int | None:
    """検出した音符を候補の楽器で鳴らし、元の音にいちばん近い楽器を返す。"""
    from .render import render_song
    from .model import Song
    if not raw or not sf2:
        return None
    t0 = min(r[0] for r in raw)
    seg = sorted((r for r in raw if r[0] < t0 + max_sec), key=lambda r: r[0])
    if len(seg) < 3:
        return None
    end = max(r[0] + r[1] for r in seg)
    a0, a1 = int(t0 * sr), int(min(len(x), (end + 0.3) * sr))
    ref = x[a0:a1]
    if len(ref) < sr // 2:
        return None
    ref_f = _logmel(ref / (np.abs(ref).max() + 1e-9), sr)
    ref_l = _ltas(ref_f)
    env_ref = envelope_feats(ref / (np.abs(ref).max() + 1e-9), sr)
    mid = int(np.median([r[2] for r in seg]))
    best, bd = None, 1e18
    for prog in CANDIDATES.get(stem, []):
        sg = Song(tempo=60.0)
        tr = Track(program=prog, reverb=0.0, volume=1.0)
        tr.notes = [Note(r[0] - t0, max(0.05, r[1]), int(r[2]), int(r[3])) for r in seg]
        sg.tracks = [tr]
        try:
            buf = render_song(sg, sf2, sr, normalize=False)
        except TypeError:
            buf = render_song(sg, sf2, sr)
        y = buf.mean(axis=1) if buf.ndim == 2 else buf
        y = y[: len(ref)]
        if len(y) < len(ref):
            y = np.pad(y, (0, len(ref) - len(y)))
        pk = np.abs(y).max()
        if pk <= 0:
            continue
        yf = _logmel(y / pk, sr)
        d = 0.5 * _feature_dist(ref_f, yf) + float(np.mean((ref_l - _ltas(yf)) ** 2))
        if env_ref is not None:
            ec = _cand_env(prog, mid, sf2, sr)
            if ec is not None:
                d += 3.0 * (env_ref[1] - ec[1]) ** 2           # 伸びる音か、すぐ消える音か
                d += 8.0 * (env_ref[0] - ec[0]) ** 2           # ゆっくり立ち上がるか
        if d < bd:
            best, bd = prog, d
    return best


STEM_TRACK = {
    "vocals": ("ボーカル", 52, False),
    "bass": ("ベース", 33, False),
    "guitar": ("ギター", 25, False),
    "piano": ("ピアノ", 0, False),
    "other": ("その他", 48, False),
    "drums": ("ドラム", 0, True),
}


def stems_to_tracks(stems: np.ndarray, which: list[str], tempo: float | None, grid: float = 0.5,
                    progress=None, sf2: str | None = None) -> tuple[list[Track], int]:
    """分離結果 → トラック。テンポは None ならドラム・ボーカルから推定。音色から近い楽器を選ぶ。"""
    names = STEMS[: stems.shape[0]]
    which = [k for k in which if k in names]
    raws: dict[str, list] = {}
    mono = {k: T.resample(stems[names.index(k)].mean(axis=0), SR) for k in which}
    guessed: dict[str, int] = {}
    for k, x in mono.items():
        pk = float(np.abs(x).max())
        # 中身がほとんど無いパート（その楽器が入っていない曲）は飛ばす
        if pk < 1e-4 or float(np.sqrt((x ** 2).mean())) < 0.004:
            raws[k] = []
            continue
        x = x / pk
        if k == "vocals":
            raws[k] = T.mono_notes(x)
        elif k == "bass":
            raws[k] = T.mono_notes(x, fmin=35.0, fmax=400.0)
        elif k in ("other", "guitar", "piano"):
            raws[k] = T.poly_notes(x)
        else:
            raws[k] = drum_notes(x, T.SR)
        if sf2 and k != "drums":
            try:
                g = match_instrument(k, x, raws[k], sf2)
                if g is not None:
                    guessed[k] = g
            except Exception:
                pass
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
        if k in guessed:
            prog = guessed[k]
            from .instruments import instrument_name
            name = f"{name}（{instrument_name(prog, False)}）"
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
        session=None, sf2: str | None = None):
    if session is None and not has_model():
        raise RuntimeError("分離モデルがありません。先にダウンロードしてください。")
    x = load_stereo(path)
    if x.shape[1] < SR:
        raise RuntimeError("音声が短すぎます。")
    if x.shape[1] > SR * 60 * 8:
        raise RuntimeError("8分より長い曲は分けてから読み込んでください。")
    sess = session or _session()
    stems = separate(x, sess, progress, cancel)
    return stems_to_tracks(stems, which, tempo, grid, progress, sf2)
