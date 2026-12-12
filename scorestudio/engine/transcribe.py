"""録音（鼻歌・楽器）→ 音符 への変換。

- 単音メロディ: YIN 法で音高を追う
- ピアノ・和音: 倍音を足し合わせた音高ごとの強さから複数音を拾う（簡易版）
結果は秒単位の音符 → テンポに合わせて拍単位へ整える。
"""
from __future__ import annotations

import threading

import numpy as np

from .model import Note

SR = 22050


def to_mono(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=np.float32)
    return x.mean(axis=1) if x.ndim == 2 else x


def resample(x: np.ndarray, sr: int, to: int = SR) -> np.ndarray:
    if sr == to:
        return x
    from math import gcd
    from scipy.signal import resample_poly
    g = gcd(sr, to)
    return resample_poly(x, to // g, sr // g).astype(np.float32)


def load_audio(path: str) -> tuple[np.ndarray, int]:
    import soundfile as sf
    x, sr = sf.read(path, dtype="float32", always_2d=True)
    return resample(to_mono(x), sr), SR


def _frames(x: np.ndarray, n: int, hop: int) -> np.ndarray:
    if len(x) < n:
        x = np.pad(x, (0, n - len(x)))
    cnt = 1 + (len(x) - n) // hop
    idx = np.arange(n)[None, :] + hop * np.arange(cnt)[:, None]
    return x[idx]


# ---------------- 単音（YIN） ----------------
def yin_track(x: np.ndarray, sr: int = SR, fmin: float = 70.0, fmax: float = 1100.0,
              hop: int = 256, n: int = 2048, thr: float = 0.18):
    """各フレームの (MIDI音高[小数], 有声か, 音量) を返す。"""
    fr = _frames(x, n, hop)
    rms = np.sqrt((fr ** 2).mean(axis=1))
    w = n // 2
    tmax = min(int(sr / fmin), w - 1)
    tmin = max(2, int(sr / fmax))
    # 差分関数 d(τ) = Σ(x_j - x_{j+τ})² を FFT で
    f = np.fft.rfft(fr, 2 * n, axis=1)
    ac = np.fft.irfft(f * np.conj(f), axis=1)[:, :w]
    cs = np.concatenate([np.zeros((len(fr), 1)), np.cumsum(fr[:, :w] ** 2, axis=1)], axis=1)
    tau = np.arange(w)
    # Σ_{j<w} x_j² + Σ_{j<w} x_{j+τ}² - 2 r(τ)
    e0 = cs[:, w][:, None]
    e1 = np.concatenate([np.zeros((len(fr), 1)),
                         np.cumsum(fr ** 2, axis=1)], axis=1)
    et = e1[:, w + tau] - e1[:, tau]
    d = e0 + et - 2 * ac
    d[:, 0] = 0
    csum = np.cumsum(d, axis=1)
    cmnd = np.ones_like(d)
    cmnd[:, 1:] = d[:, 1:] * tau[1:] / np.maximum(csum[:, 1:], 1e-9)
    midi = np.zeros(len(fr))
    voiced = np.zeros(len(fr), bool)
    gate = max(0.01, rms.max() * 0.08)
    for i in range(len(fr)):
        if rms[i] < gate:
            continue
        c = cmnd[i, tmin:tmax]
        below = np.where(c < thr)[0]
        if len(below):
            k = below[0]
            while k + 1 < len(c) and c[k + 1] < c[k]:
                k += 1
        else:
            k = int(np.argmin(c))
            if c[k] > 0.35:
                continue
        t = k + tmin
        if 1 <= t < w - 1:   # 放物線補間
            a, b, g = cmnd[i, t - 1], cmnd[i, t], cmnd[i, t + 1]
            den = a - 2 * b + g
            if abs(den) > 1e-12:
                t = t + 0.5 * (a - g) / den
        if not np.isfinite(t) or t < 2:          # 補間が外れた（ノイズ・極端な波形）フレームは無声扱い
            continue
        mv = 69 + 12 * np.log2(sr / t / 440.0)
        if not np.isfinite(mv):
            continue
        midi[i] = mv
        voiced[i] = True
    return midi, voiced, rms


def mono_notes(x: np.ndarray, sr: int = SR, min_ms: float = 90.0, fmin: float = 70.0, fmax: float = 1100.0) -> list[tuple[float, float, int, int]]:
    """(開始秒, 長さ秒, MIDI音高, 強さ) の一覧。"""
    hop = 256
    midi, voiced, rms = yin_track(x, sr, fmin=fmin, fmax=fmax, hop=hop)
    # 中央値フィルタで揺れを均す
    m = midi.copy()
    for i in range(len(m)):
        if voiced[i]:
            seg = [midi[j] for j in range(max(0, i - 2), min(len(m), i + 3)) if voiced[j]]
            m[i] = float(np.median(seg))
    fps = sr / hop
    notes = []
    cur = None   # [start_i, pitch_sum, count, rms_max, ref]
    for i in range(len(m) + 1):
        ok = i < len(m) and voiced[i]
        if ok and cur is not None and abs(m[i] - cur[4]) > 0.7:
            ok_same = False
        else:
            ok_same = True
        if cur is not None and (not ok or not ok_same):
            if (i - cur[0]) / fps * 1000 >= min_ms:
                notes.append((cur[0] / fps, (i - cur[0]) / fps, int(round(np.median(cur[5]))), cur[3]))
            cur = None
        if ok and cur is None:
            cur = [i, 0, 0, 0.0, m[i], []]
        if ok and cur is not None:
            cur[5].append(m[i])
            cur[3] = max(cur[3], float(rms[i]))
            cur[4] = float(np.median(cur[5]))
    if not notes:
        return []
    # 音が切り替わる所は、窓の広がりの分だけ検出が遅れるので少し戻す
    lag = 0.06
    for k in range(1, len(notes)):
        ps, pl, pp, pv = notes[k - 1]
        s0, l0, p0, v0 = notes[k]
        if s0 - (ps + pl) < 2.5 / fps:
            notes[k - 1] = (ps, pl - lag, pp, pv)
            notes[k] = (s0 - lag, l0 + lag, p0, v0)
    top = max(n[3] for n in notes)
    return [(s, l, p, int(np.clip(50 + 70 * v / top, 40, 120))) for s, l, p, v in notes]


# ---------------- 和音（簡易） ----------------
def poly_notes(x: np.ndarray, sr: int = SR, max_voices: int = 5,
               min_ms: float = 100.0) -> list[tuple[float, float, int, int]]:
    n, hop = 4096, 512
    fr = _frames(x, n, hop) * np.hanning(n)[None, :]
    mag = np.abs(np.fft.rfft(fr, axis=1))
    mag = np.log1p(mag * 20)
    freqs = np.fft.rfftfreq(n, 1 / sr)
    pitches = np.arange(36, 97)          # C2〜C7
    f0 = 440.0 * 2 ** ((pitches - 69) / 12)
    sal = np.zeros((len(fr), len(pitches)))
    for hnum, wgt in ((1, 1.0), (2, 0.7), (3, 0.5), (4, 0.35)):
        bins = np.round(f0 * hnum / (sr / n)).astype(int)
        ok = bins < mag.shape[1] - 1
        b = np.clip(bins, 1, mag.shape[1] - 2)
        v = np.maximum.reduce([mag[:, b - 1], mag[:, b], mag[:, b + 1]])
        sal += wgt * v * ok[None, :]
    # 隣り合う音との差（ピーク強調）と、倍音（1オクターブ上など）の抑制
    base = sal - np.maximum(np.roll(sal, 1, axis=1), np.roll(sal, -1, axis=1)) * 0.6
    base = np.maximum(base, 0)
    act = np.zeros_like(base, dtype=bool)
    gmax = base.max() if base.size else 0
    if gmax <= 0:
        return []
    for i in range(len(base)):
        row = base[i]
        fm = row.max()
        if fm < gmax * 0.12:
            continue
        order = np.argsort(-row)[:max_voices]
        chosen = []
        for j in order:
            if row[j] < fm * 0.55:
                break
            # 下の音の倍音（1・1.5・2・2.3 オクターブ上）なら除外
            if any((j - c) in (12, 19, 24, 28) for c in chosen):
                continue
            if j + 12 < len(row) and row[j] < row[j + 12] * 0.95:   # 1オクターブ上が強い＝その倍音の可能性
                continue
            chosen.append(j)
        for j in chosen:
            act[i, j] = True
    # 短い穴を埋めてから音符化
    fps = sr / hop
    min_f = max(1, int(min_ms / 1000 * fps))
    notes = []
    for j in range(len(pitches)):
        col = act[:, j].copy()
        for i in range(1, len(col) - 1):          # 1フレームの抜けは埋める
            if not col[i] and col[i - 1] and col[i + 1]:
                col[i] = True
        i = 0
        while i < len(col):
            if col[i]:
                s = i
                while i < len(col) and col[i]:
                    i += 1
                if i - s >= min_f:
                    vel = float(base[s:i, j].max() / gmax)
                    notes.append((s / fps + n * 0.65 / sr, (i - s) / fps, int(pitches[j]),
                                  int(np.clip(45 + 75 * vel, 40, 120))))
            else:
                i += 1
    notes.sort(key=lambda t: (t[0], t[2]))
    return notes


# ---------------- 拍への整形 ----------------
def estimate_tempo(onsets: list[float], lo: int = 70, hi: int = 160) -> int:
    """音の始まりが 16 分音符の格子に最も合うテンポを探す。"""
    if len(onsets) < 3:
        return 120
    on = np.array(onsets)
    best, best_err = 120, 1e9
    for bpm in range(lo, hi + 1):
        grid = 60.0 / bpm / 2
        e = on / grid
        err = np.abs(e - np.round(e)).mean() + 0.0015 * abs(bpm - 100)
        if err < best_err:
            best, best_err = bpm, err
    return best


def to_notes(raw, tempo: float, grid: float = 0.25, offset_first: bool = True) -> list[Note]:
    """秒 → 拍。先頭の無音は詰め、grid 拍単位に丸める。"""
    if not raw:
        return []
    t0 = min(r[0] for r in raw) if offset_first else 0.0
    b = tempo / 60.0
    out = []
    for s, l, p, v in raw:
        st = round((s - t0) * b / grid) * grid
        ln = max(grid, round(l * b / grid) * grid)
        out.append(Note(float(st), float(ln), int(p), int(v)))
    # 同じ高さの重なりを整理
    out.sort(key=lambda n: (n.pitch, n.start))
    res = []
    for n in out:
        if res and res[-1].pitch == n.pitch and n.start < res[-1].start + res[-1].length:
            prev = res[-1]
            prev.length = max(prev.length, n.start + n.length - prev.start)
        else:
            res.append(n)
    # 単音メロディの場合に備え、次の音の頭で切る処理は呼び出し側で
    res.sort(key=lambda n: (n.start, n.pitch))
    return res


def trim_overlaps(notes: list[Note]) -> list[Note]:
    """単音メロディ用: 次の音が始まる前に前の音を終わらせる。"""
    ns = sorted(notes, key=lambda n: n.start)
    for a, b in zip(ns, ns[1:]):
        if a.start + a.length > b.start:
            a.length = max(0.25, b.start - a.start)
    return ns


def analyze(x: np.ndarray, sr: int, mode: str, tempo: float | None, grid: float = 0.5) -> tuple[list[Note], int]:
    """mode: 'mono' | 'poly'。tempo=None なら自動推定。戻り値: (音符, テンポ)"""
    x = x.astype(np.float32)
    pk = float(np.abs(x).max()) if len(x) else 0.0
    if pk < 1e-4:
        return [], int(tempo or 120)
    x = x / pk
    raw = mono_notes(x, sr) if mode == "mono" else poly_notes(x, sr)
    if not raw:
        return [], int(tempo or 120)
    bpm = int(tempo) if tempo else estimate_tempo([r[0] for r in raw])
    notes = to_notes(raw, bpm, grid)
    if mode == "mono":
        notes = trim_overlaps(notes)
    return notes, bpm


# ---------------- 録音 ----------------
def list_input_devices() -> list[dict]:
    try:
        import sounddevice as sd
        apis = sd.query_hostapis()
        res = []
        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] > 0:
                res.append({"index": i, "name": d["name"], "api": apis[d["hostapi"]]["name"]})
        return res
    except Exception:
        return []


class Recorder:
    def __init__(self, device: int | None = None, sr: int = 44100):
        self.device, self.sr = device, sr
        self.chunks: list[np.ndarray] = []
        self.level = 0.0
        self.stream = None
        self.error = ""
        self._open = False

    def start(self):
        import sounddevice as sd

        def cb(indata, frames, t, status):
            if not self._open:
                return
            m = indata.mean(axis=1).copy()
            self.chunks.append(m)
            self.level = float(np.abs(m).max())

        try:
            self._open = True
            self.stream = sd.InputStream(samplerate=self.sr, channels=1, device=self.device,
                                         dtype="float32", callback=cb)
            self.stream.start()
        except Exception as e:
            self._open = False
            self.error = str(e)
            self.stream = None

    def stop(self) -> tuple[np.ndarray, int]:
        """録音を止めて、録れた音を返す。デバイスを閉じる処理は別スレッドに任せ、
        ドライバーが返事をしなくても画面が固まらないようにする。"""
        self._open = False                      # これ以降の音は受け取らない
        stream, self.stream = self.stream, None
        if stream is not None:
            def close():
                for fn in ("abort", "close"):    # stop() は再生待ちで止まることがあるので abort で即終了
                    try:
                        getattr(stream, fn)()
                    except Exception:
                        pass
            th = threading.Thread(target=close, name="recorder-close", daemon=True)
            th.start()
            th.join(0.4)                        # 長くても少しだけ待つ。それ以上は待たない
        x = np.concatenate(self.chunks) if self.chunks else np.zeros(0, np.float32)
        return resample(x, self.sr), SR

    @property
    def seconds(self) -> float:
        return sum(len(c) for c in self.chunks) / self.sr
