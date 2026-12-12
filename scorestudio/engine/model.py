"""曲データ（拍単位。四分音符 = 1.0 拍）。"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field, asdict
from pathlib import Path

from .instruments import instrument_name

FILE_VERSION = 1


@dataclass
class Note:
    start: float          # 拍
    length: float         # 拍
    pitch: int            # MIDI ノート番号
    velocity: int = 96
    lyric: str = ""       # 歌詞（1 モーラ。歌声トラックで使用）
    voice: int = 1        # 声部（1=上・2=下）。楽譜で同じ段に 2 つの旋律を書くとき
    staff: int = 0        # 大譜表のどちらの段か（0=自動 / 1=上 / 2=下）
    spell: int = 0        # 表記（0=自動 / 1=♯で書く / -1=♭で書く）

    @property
    def end(self) -> float:
        return self.start + self.length


@dataclass
class Track:
    name: str = "トラック"
    program: int = 0
    drum: bool = False
    volume: float = 0.8   # 0.0-1.0
    pan: float = 0.0      # -1.0 (左) 〜 +1.0 (右)
    mute: bool = False
    solo: bool = False
    reverb: float = 0.3   # 0.0-1.0
    voice: int = 0        # 0=楽器で再生 / >0=VOICEVOX の歌い手（スタイルID）で歌わせる
    voice_name: str = ""  # 例「ずんだもん（ソング）」。クレジット表記用
    clef: str = "auto"    # 音部記号: auto / treble / bass / grand(大譜表) / alto / tenor / treble8(ギター)
    notes: list[Note] = field(default_factory=list)

    def sort(self):
        self.notes.sort(key=lambda n: (n.start, n.pitch))

    @property
    def display_instrument(self) -> str:
        if self.voice:
            return "歌声：" + (self.voice_name or f"VOICEVOX {self.voice}")
        return instrument_name(self.program, self.drum)


@dataclass
class Chord:
    start: float          # 拍
    name: str             # 例 "C", "Am7", "G/B", "F#m7-5"


_MAJOR = {"C": 0, "G": 1, "D": 2, "A": 3, "E": 4, "B": 5, "F#": 6, "C#": 7,
          "F": -1, "Bb": -2, "Eb": -3, "Ab": -4, "Db": -5, "Gb": -6, "Cb": -7}
_MINOR = {"A": 0, "E": 1, "B": 2, "F#": 3, "C#": 4, "G#": 5, "D#": 6, "A#": 7,
          "D": -1, "G": -2, "C": -3, "F": -4, "Bb": -5, "Eb": -6, "Ab": -7}


def fifths_of(v) -> int:
    """調号を「♯＋／♭−の数」（整数）にそろえる。古いデータにある "Bb" や "Em" のような文字も受け付ける。"""
    if isinstance(v, bool):
        return 0
    if isinstance(v, (int, float)):
        return max(-7, min(7, int(v)))
    t = str(v).strip().replace("-", "b")
    try:
        return max(-7, min(7, int(t)))
    except ValueError:
        pass
    minor = t.endswith("m") and len(t) > 1
    return (_MINOR if minor else _MAJOR).get(t[:-1] if minor else t, 0)


@dataclass
class Song:
    title: str = "新しい曲"
    tempo: float = 120.0          # BPM
    beats_per_bar: int = 4        # 拍子（分子）
    beat_unit: int = 4            # 拍子（分母）
    key: int = 0                  # 調号（シャープ+/フラット-の数）
    tracks: list[Track] = field(default_factory=list)
    chords: list[Chord] = field(default_factory=list)   # コード（曲全体で 1 本）

    # ---- 時間計算 ----
    @property
    def bar_length(self) -> float:
        """1 小節の長さ（四分音符拍）。"""
        return self.beats_per_bar * 4.0 / self.beat_unit

    def beats_to_seconds(self, beats: float) -> float:
        return beats * 60.0 / self.tempo

    def seconds_to_beats(self, sec: float) -> float:
        return sec * self.tempo / 60.0

    def chord_at(self, beat: float) -> Chord | None:
        """その拍で鳴っているコード。"""
        cur = None
        for c in sorted(self.chords, key=lambda c: c.start):
            if c.start <= beat + 1e-6:
                cur = c
        return cur

    def set_chord(self, beat: float, name: str):
        """beat にコードを置く（空文字なら消す）。"""
        self.chords = [c for c in self.chords if abs(c.start - beat) > 1e-6]
        if name.strip():
            self.chords.append(Chord(round(beat, 4), name.strip()))
        self.chords.sort(key=lambda c: c.start)

    def end_beat(self) -> float:
        e = 0.0
        for t in self.tracks:
            for n in t.notes:
                e = max(e, n.end)
        return e

    def length_bars(self, minimum: int = 8) -> int:
        import math
        return max(minimum, int(math.ceil(self.end_beat() / self.bar_length)) + 1)

    # ---- 再生対象 ----
    def audible_tracks(self) -> list[Track]:
        solos = [t for t in self.tracks if t.solo]
        if solos:
            return [t for t in solos if not t.mute]
        return [t for t in self.tracks if not t.mute]

    # ---- 保存 ----
    def to_dict(self) -> dict:
        d = asdict(self)
        d["version"] = FILE_VERSION
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Song":
        tracks = []
        for td in d.get("tracks", []):
            notes = [Note(**{k: v for k, v in nd.items() if k in Note.__dataclass_fields__})
                     for nd in td.get("notes", [])]
            td = {k: v for k, v in td.items() if k != "notes" and k in Track.__dataclass_fields__}
            tracks.append(Track(**td, notes=notes))
        chords = [Chord(float(c.get("start", 0)), str(c.get("name", ""))) for c in d.get("chords", [])
                  if isinstance(c, dict) and c.get("name")]
        kw = {k: v for k, v in d.items() if k in cls.__dataclass_fields__ and k not in ("tracks", "chords")}
        kw["key"] = fifths_of(kw.get("key", 0))
        return cls(**kw, tracks=tracks, chords=chords)

    def save(self, path: str | Path):
        Path(path).write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "Song":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    def clone(self) -> "Song":
        return copy.deepcopy(self)


def demo_song() -> Song:
    """起動時・テスト用のサンプル曲（きらきら星＋伴奏＋ドラム）。"""
    s = Song(title="サンプル：きらきら星", tempo=100)
    mel = Track(name="メロディ", program=73, pan=0.0, volume=0.85)
    tune = [60, 60, 67, 67, 69, 69, 67, None, 65, 65, 64, 64, 62, 62, 60, None]
    for i, p in enumerate(tune):
        if p is None:
            continue
        ln = 2.0 if i in (6, 14) else 1.0
        mel.notes.append(Note(i * 1.0, ln * 0.95, p, 100))
    pno = Track(name="ピアノ", program=0, pan=-0.35, volume=0.7)
    chords = [(48, 52, 55), (53, 57, 60), (48, 52, 55), (43, 47, 50)]
    for bar, ch in enumerate(chords):
        for b in range(4):
            for p in ch:
                pno.notes.append(Note(bar * 4 + b, 0.9, p + 12, 70))
    bass = Track(name="ベース", program=33, pan=0.1, volume=0.8)
    for bar, ch in enumerate(chords):
        bass.notes.append(Note(bar * 4, 1.9, ch[0] - 12, 95))
        bass.notes.append(Note(bar * 4 + 2, 1.9, ch[0] - 12, 85))
    drm = Track(name="ドラム", program=0, drum=True, pan=0.0, volume=0.7)
    for bar in range(4):
        for b in range(4):
            drm.notes.append(Note(bar * 4 + b, 0.25, 36 if b % 2 == 0 else 38, 100))
            drm.notes.append(Note(bar * 4 + b, 0.25, 42, 70))
            drm.notes.append(Note(bar * 4 + b + 0.5, 0.25, 42, 55))
    strings = Track(name="ストリングス", program=48, pan=0.4, volume=0.5)
    for bar, ch in enumerate(chords):
        for p in ch:
            strings.notes.append(Note(bar * 4, 3.9, p + 12, 60))
    s.tracks = [mel, pno, strings, bass, drm]
    return s
