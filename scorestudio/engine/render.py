"""曲 → 音声（float32 ステレオ）へのオフラインレンダリング。"""
from __future__ import annotations

import threading
from typing import Callable

import numpy as np

from .fluid import Synth
from .model import Song, Track

TAIL_SECONDS = 2.5
MAX_CHANNELS = 64
MAX_SYNTH_SR = 96000

_cache: dict[tuple, Synth] = {}
_cache_lock = threading.RLock()   # 同じスレッドから入れ子で取れるように


def get_synth(sf2: str, sr: int) -> Synth:
    key = (str(sf2), int(sr))
    with _cache_lock:
        s = _cache.get(key)
        if s is None:
            # 古いものを捨てる（メモリ節約）
            for k in list(_cache):
                _cache.pop(k).close()
            s = Synth(sf2, sr, channels=MAX_CHANNELS)
            _cache[key] = s
        return s


def pan_to_cc(pan: float) -> int:
    return int(round((max(-1.0, min(1.0, pan)) + 1.0) * 63.5))


def configure_channel(syn: Synth, ch: int, t: Track):
    syn.setup_channel(ch, t.program, t.drum)
    syn.cc(ch, 7, int(round(max(0.0, min(1.0, t.volume)) * 127)))
    syn.cc(ch, 11, 127)
    syn.cc(ch, 10, pan_to_cc(t.pan))
    syn.cc(ch, 91, int(round(max(0.0, min(1.0, t.reverb)) * 127)))
    syn.cc(ch, 93, 0)


def _events(song: Song, tracks: list[tuple[int, Track]], sr: int):
    """(sample, order, kind, ch, pitch, vel)。order: 0=off,1=on"""
    ev = []
    for ch, t in tracks:
        # 同じ音程の重なりを解消
        by_pitch: dict[int, list] = {}
        for n in sorted(t.notes, key=lambda n: n.start):
            if n.length <= 0:
                continue
            by_pitch.setdefault(n.pitch, []).append([n.start, n.end, n.velocity])
        for p, lst in by_pitch.items():
            for i in range(len(lst) - 1):
                if lst[i][1] > lst[i + 1][0]:
                    lst[i][1] = max(lst[i][0] + 1e-3, lst[i + 1][0])
            for s, e, v in lst:
                s_smp = int(round(song.beats_to_seconds(s) * sr))
                e_smp = int(round(song.beats_to_seconds(e) * sr))
                e_smp = max(e_smp, s_smp + 1)
                ev.append((s_smp, 1, ch, p, v))
                ev.append((e_smp, 0, ch, p, 0))
    ev.sort(key=lambda x: (x[0], x[1]))
    return ev


def render_song(song: Song, sf2: str, sr: int = 48000,
                only_track: int | None = None,
                progress: Callable[[float], None] | None = None,
                cancel: threading.Event | None = None,
                normalize: bool = True) -> np.ndarray:
    """曲全体をレンダリングして (frames, 2) float32 を返す。"""
    if sr > MAX_SYNTH_SR:
        # FluidSynth の上限は 96kHz。半分のレートで生成して高品位に 2 倍アップサンプリング
        from .export import resample
        base = sr // 2
        a = render_song(song, sf2, base, only_track, progress, cancel, normalize=False)
        a = resample(a, base, sr)
        return safe_level(a) if normalize else a
    with _cache_lock:
        syn = get_synth(sf2, sr)      # 取り出しと使用を同じロックの中で（別スレッドに捨てられないように）
        syn.reset()
        syn.all_off()
        audible = set(id(t) for t in song.audible_tracks())
        sel: list[tuple[int, Track]] = []
        voices: list[Track] = []
        for i, t in enumerate(song.tracks[:MAX_CHANNELS]):
            if only_track is not None:
                if i != only_track:
                    continue
            elif id(t) not in audible:
                continue
            if t.voice:
                voices.append(t)        # 歌声は VOICEVOX で別に作って重ねる
                continue
            sel.append((i, t))
            configure_channel(syn, i, t)
        ev = _events(song, sel, sr)
        last = ev[-1][0] if ev else 0
        total = last + int(TAIL_SECONDS * sr)
        out = np.zeros((total, 2), dtype=np.float32)
        pos = 0
        CH = 4096
        idx = 0
        while pos < total:
            if cancel is not None and cancel.is_set():
                raise InterruptedError("キャンセルされました")
            while idx < len(ev) and ev[idx][0] <= pos:
                smp, on, ch, p, v = ev[idx]
                if on:
                    syn.noteon(ch, p, v)
                else:
                    syn.noteoff(ch, p)
                idx += 1
            nxt = ev[idx][0] if idx < len(ev) else total
            n = max(1, min(CH, nxt - pos, total - pos))
            out[pos:pos + n] = syn.render(n)
            pos += n
            if progress and (pos // CH) % 32 == 0:
                progress(pos / total)
        syn.all_off()
    if voices:
        from .voicevox import service
        for k, vt in enumerate(voices):
            v = service.render_track(song, vt, sr, cancel=cancel,
                                     progress=(lambda f, k=k: progress((k + f) / len(voices))) if progress else None)
            if len(v) > len(out):
                out = np.concatenate([out, np.zeros((len(v) - len(out) + int(0.5 * sr), 2), np.float32)])
            out[:len(v)] += v
    if progress:
        progress(1.0)
    if normalize:
        out = safe_level(out)
    return out


def safe_level(x: np.ndarray, ceiling_db: float = -1.0, max_gain_db: float = 12.0) -> np.ndarray:
    """ピークを上限（-1dBFS）に揃える。小さすぎる音は最大 +12dB まで持ち上げる。"""
    peak = float(np.max(np.abs(x))) if x.size else 0.0
    if peak <= 1e-6:
        return x.astype(np.float32, copy=False)
    ceil = 10 ** (ceiling_db / 20)
    g = min(ceil / peak, 10 ** (max_gain_db / 20))
    return (x * g).astype(np.float32, copy=False)
