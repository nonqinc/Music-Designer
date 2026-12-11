"""五線譜上の編集操作（画面に依存しない。曲データを直接書き換える）。

音符は (トラック番号, 開始拍, 音高, 声部) の「鍵」で指す。
"""
from __future__ import annotations

from .model import Note, Song
from .notation import staff_of, resolve_clef

BASE = {"w": 4.0, "h": 2.0, "q": 1.0, "e": 0.5, "s": 0.25, "t": 0.125}
GRID_MIN = 0.125


def length_value(base: str, dot: bool = False, triplet: bool = False) -> float:
    v = BASE[base]
    if dot:
        v *= 1.5
    if triplet:
        v *= 2.0 / 3.0
    return v


def resolve(song: Song, keys) -> list[tuple[int, Note]]:
    """鍵 → 曲の中の実際の音符。"""
    want = set(keys)
    res = []
    for ti, t in enumerate(song.tracks):
        for n in t.notes:
            if (ti, n.start, n.pitch, n.voice) in want:
                res.append((ti, n))
    return res


def keys_of(pairs) -> list[tuple]:
    return [(ti, n.start, n.pitch, n.voice) for ti, n in pairs]


def snap(t: float, grid: float) -> float:
    return round(t / grid) * grid if grid > 0 else t


def add_note(song: Song, ti: int, st: int, t: float, pitch: int, length: float, voice: int = 1,
             velocity: int = 96) -> tuple | None:
    tr = song.tracks[ti]
    if any(abs(n.start - t) < 1e-6 and n.pitch == pitch and n.voice == voice for n in tr.notes):
        return None
    n = Note(round(t, 5), round(length, 5), int(pitch), velocity)
    n.voice = voice
    if resolve_clef(tr) == "grand":
        n.staff = st
    tr.notes.append(n)
    tr.sort()
    return (ti, n.start, n.pitch, n.voice)


def delete(song: Song, keys) -> int:
    pairs = resolve(song, keys)
    for ti, n in pairs:
        song.tracks[ti].notes.remove(n)
    return len(pairs)


def set_length(song: Song, keys, length: float) -> list[tuple]:
    pairs = resolve(song, keys)
    for ti, n in pairs:
        n.length = round(length, 5)
    return keys_of(pairs)


def shift_pitch(song: Song, keys, semis: int) -> list[tuple]:
    pairs = resolve(song, keys)
    for ti, n in pairs:
        n.pitch = max(0, min(127, n.pitch + semis))
        if semis > 0:
            n.spell = 1 if n.spell >= 0 else n.spell
        elif semis < 0:
            n.spell = -1 if n.spell <= 0 else n.spell
    return keys_of(pairs)


def set_pitch(song: Song, keys, pitch: int) -> list[tuple]:
    pairs = resolve(song, keys)
    for ti, n in pairs:
        n.pitch = max(0, min(127, int(pitch)))
    return keys_of(pairs)


def accidental(song: Song, keys, kind: str) -> list[tuple]:
    """kind: 'sharp' | 'flat' | 'natural'"""
    pairs = resolve(song, keys)
    black = {1, 3, 6, 8, 10}
    for ti, n in pairs:
        if kind == "sharp":
            n.pitch = min(127, n.pitch + 1)
            n.spell = 1
        elif kind == "flat":
            n.pitch = max(0, n.pitch - 1)
            n.spell = -1
        else:
            if n.pitch % 12 in black:
                n.pitch -= 1
            n.spell = 0
    return keys_of(pairs)


def set_voice(song: Song, keys, voice: int) -> list[tuple]:
    pairs = resolve(song, keys)
    for ti, n in pairs:
        n.voice = voice
    return keys_of(pairs)


def flip_staff(song: Song, keys) -> list[tuple]:
    pairs = resolve(song, keys)
    for ti, n in pairs:
        tr = song.tracks[ti]
        if resolve_clef(tr) == "grand":
            n.staff = 2 if staff_of(tr, n, "grand") == 1 else 1
    return keys_of(pairs)


def move(song: Song, keys, dt: float, dpitch: int) -> list[tuple]:
    pairs = resolve(song, keys)
    for ti, n in pairs:
        n.start = max(0.0, round(n.start + dt, 5))
        n.pitch = max(0, min(127, n.pitch + dpitch))
    song.tracks and [t.sort() for t in song.tracks]
    return keys_of(pairs)


def make_rest(song: Song, ti: int, st: int, t: float, length: float, voice: int = 1) -> int:
    """[t, t+length) の範囲の音を消して休符にする（その段・その声部だけ）。"""
    tr = song.tracks[ti]
    clef = resolve_clef(tr)
    gone = [n for n in tr.notes
            if staff_of(tr, n, clef) == st and n.voice == voice and t - 1e-6 <= n.start < t + length - 1e-6]
    for n in gone:
        tr.notes.remove(n)
    return len(gone)


def copy(song: Song, keys) -> dict:
    pairs = resolve(song, keys)
    if not pairs:
        return {}
    t0 = min(n.start for _, n in pairs)
    return {"t0": t0, "items": [(ti, n.start - t0, n.length, n.pitch, n.velocity, n.voice, n.staff, n.spell)
                                for ti, n in pairs]}


def paste(song: Song, clip: dict, t: float, ti_override: int | None = None) -> list[tuple]:
    out = []
    for ti, off, ln, p, vel, voice, staff, spell in clip.get("items", []):
        ti = ti if ti_override is None else ti_override
        if ti >= len(song.tracks):
            continue
        n = Note(round(t + off, 5), ln, p, vel)
        n.voice, n.staff, n.spell = voice, staff, spell
        song.tracks[ti].notes.append(n)
        song.tracks[ti].sort()
        out.append((ti, n.start, n.pitch, n.voice))
    return out
