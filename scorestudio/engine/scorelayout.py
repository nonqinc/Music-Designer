"""Verovio の SVG から、楽譜上の位置（段・小節・音符）を読み取る。

座標はすべて Verovio の内部単位（ページ余白込み）。画面の点へは Layout.k を掛ける。
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from fractions import Fraction

from .notation import CLEFS

SVG = "{http://www.w3.org/2000/svg}"
XL = "{http://www.w3.org/1999/xlink}"
LETTERS = "CDEFGAB"
NAT = [0, 2, 4, 5, 7, 9, 11]
SHARP_ORDER = "FCGDAEB"


@dataclass
class Elem:
    id: str
    kind: str          # note / rest
    x: float           # 符頭の中心
    y: float
    measure: int
    staff: int         # 段の並び順（0〜）


@dataclass
class StaffBox:
    measure: int
    staff: int
    x0: float
    x1: float
    ys: list[float]    # 5 本の線（上→下）

    @property
    def sp(self) -> float:
        return (self.ys[-1] - self.ys[0]) / 4

    @property
    def top(self) -> float:
        return self.ys[0]

    @property
    def bottom(self) -> float:
        return self.ys[-1]


@dataclass
class Layout:
    iw: float = 1.0
    ih: float = 1.0
    mx: float = 0.0
    my: float = 0.0
    k: float = 1.0                       # 画面 px / 内部単位
    elems: dict[str, Elem] = field(default_factory=dict)
    boxes: list[StaffBox] = field(default_factory=list)
    nmeasures: int = 0
    m0: int = 0                          # このページの最初の小節（通し番号）

    # ---- 座標変換 ----
    def px(self, x: float, y: float) -> tuple[float, float]:
        return (x + self.mx) * self.k, (y + self.my) * self.k

    def unpx(self, X: float, Y: float) -> tuple[float, float]:
        return X / self.k - self.mx, Y / self.k - self.my

    # ---- 当たり判定 ----
    def box_at(self, x: float, y: float) -> StaffBox | None:
        best, bd = None, 1e18
        for b in self.boxes:
            if not (b.x0 - 1 <= x <= b.x1 + 1):
                continue
            if b.top - b.sp * 5 <= y <= b.bottom + b.sp * 5:
                d = 0 if b.top <= y <= b.bottom else min(abs(y - b.top), abs(y - b.bottom))
                if d < bd:
                    best, bd = b, d
        return best

    def box_for(self, measure: int, staff: int) -> StaffBox | None:
        for b in self.boxes:
            if b.measure == measure and b.staff == staff:
                return b
        return None

    def elem_at(self, x: float, y: float, kinds=("note", "rest")) -> Elem | None:
        best, bd = None, 1e18
        for e in self.elems.values():
            if e.kind not in kinds:
                continue
            b = self.box_for(e.measure, e.staff)
            sp = b.sp if b else 180
            dx, dy = abs(x - e.x), abs(y - e.y)
            if dx <= sp * 0.9 and dy <= sp * (0.6 if e.kind == "note" else 1.3):
                d = dx * dx + dy * dy * 2
                if d < bd:
                    best, bd = e, d
        return best

    # ---- 時間 ↔ 横位置 ----
    def anchors(self, measure: int, idmap: dict, bar: Fraction) -> list[tuple[Fraction, float]]:
        pts: dict[Fraction, list[float]] = {}
        for e in self.elems.values():
            if e.measure != measure:
                continue
            info = idmap.get(e.id)
            if not info:
                continue
            pts.setdefault(Fraction(info["at"]), []).append(e.x)
        res = sorted((t, min(xs)) for t, xs in pts.items())
        b = next((b for b in self.boxes if b.measure == measure), None)
        if b:
            m0 = bar * measure
            if not res or res[0][0] > m0:
                res.insert(0, (m0, b.x0 + (b.x1 - b.x0) * 0.08))
            res.append((m0 + bar, b.x1))
        return res

    def time_at(self, x: float, measure: int, idmap: dict, bar: Fraction) -> float:
        a = self.anchors(measure, idmap, bar)
        if not a:
            return float(bar * measure)
        if x <= a[0][1]:
            return float(a[0][0])
        for (t0, x0), (t1, x1) in zip(a, a[1:]):
            if x0 <= x <= x1:
                return float(t0) + float(t1 - t0) * (x - x0) / max(1e-6, x1 - x0)
        return float(a[-1][0])

    def x_at(self, t: float, staff: int, idmap: dict, bar: Fraction) -> tuple[float, int] | None:
        m = int(Fraction(t).limit_denominator(96) // bar)
        m = max(self.m0, min(m, self.m0 + self.nmeasures - 1))
        a = self.anchors(m, idmap, bar)
        if not a:
            return None
        for (t0, x0), (t1, x1) in zip(a, a[1:]):
            if float(t0) <= t <= float(t1):
                return x0 + (x1 - x0) * (t - float(t0)) / max(1e-9, float(t1 - t0)), m
        return a[-1][1], m


def parse(svg: str, m0: int = 0) -> Layout:
    lay = Layout()
    lay.m0 = m0
    m = re.search(r'class="definition-scale"[^>]*viewBox="0 0 ([\d.]+) ([\d.]+)"', svg)
    if m:
        lay.iw, lay.ih = float(m.group(1)), float(m.group(2))
    m = re.search(r'class="page-margin" transform="translate\(([-\d.]+),\s*([-\d.]+)\)"', svg)
    if m:
        lay.mx, lay.my = float(m.group(1)), float(m.group(2))
    root = ET.fromstring(svg)
    mi = [m0 - 1]

    def cls(el):
        return (el.get("class") or "").split()

    def use_xy(el):
        u = el.find(f".//{SVG}use")
        if u is None:
            return None
        tm = re.search(r"translate\(([-\d.]+),\s*([-\d.]+)\)", u.get("transform") or "")
        if tm:
            return float(tm.group(1)), float(tm.group(2))
        return float(u.get("x") or 0), float(u.get("y") or 0)

    def walk(el, measure, staff, sp):
        c = cls(el)
        if "measure" in c:
            mi[0] += 1
            measure, si = mi[0], 0
            for ch in el:
                if "staff" in cls(ch):
                    walk_staff(ch, measure, si)
                    si += 1
                else:
                    walk(ch, measure, None, sp)
            return
        for ch in el:
            walk(ch, measure, staff, sp)

    def walk_staff(el, measure, si):
        ys, x0, x1 = [], None, None
        for p in el.findall(f"{SVG}path"):
            mm = re.match(r"M([-\d.]+) ([-\d.]+) L([-\d.]+) ([-\d.]+)", p.get("d") or "")
            if mm and abs(float(mm.group(2)) - float(mm.group(4))) < 1:
                ys.append(float(mm.group(2)))
                x0, x1 = float(mm.group(1)), float(mm.group(3))
        if len(ys) >= 5:
            ys = sorted(ys)[:5]
            box = StaffBox(measure, si, x0, x1, ys)
            lay.boxes.append(box)
            sp = box.sp
        else:
            sp = 180.0
        for g in el.iter(f"{SVG}g"):
            c = cls(g)
            if "note" in c and g.get("id"):
                head = None
                for h in g.iter(f"{SVG}g"):
                    if "notehead" in cls(h):
                        head = use_xy(h)
                        break
                if head is None:
                    continue
                lay.elems[g.get("id")] = Elem(g.get("id"), "note", head[0] + sp * 0.59, head[1], measure, si)
            elif ("rest" in c or "mRest" in c) and g.get("id"):
                xy = use_xy(g)
                if xy:
                    lay.elems[g.get("id")] = Elem(g.get("id"), "rest", xy[0] + sp * 0.5,
                                                  xy[1] if "rest" in c else (box.ys[1] if len(ys) >= 5 else xy[1]),
                                                  measure, si)

    walk(root, None, None, 180.0)
    lay.nmeasures = mi[0] + 1 - m0
    return lay


# ---------------- 音の高さ ↔ 縦位置 ----------------
def key_alter(letter: str, fifths: int) -> int:
    if fifths > 0 and letter in SHARP_ORDER[:fifths]:
        return 1
    if fifths < 0 and letter in SHARP_ORDER[::-1][:-fifths]:
        return -1
    return 0


def dia_of(letter: str, octave: int) -> int:
    return octave * 7 + LETTERS.index(letter)


def bottom_dia(clef: str) -> int:
    l, o = CLEFS.get(clef, CLEFS["treble"])[1]
    return dia_of(l, o)


def pitch_at(box: StaffBox, y: float, clef: str, fifths: int) -> tuple[int, int]:
    """縦位置 → (MIDI 音, 段内の位置[線・間の番号])。調号の♯♭を反映。"""
    step = round((box.bottom - y) / (box.sp / 2))
    d = bottom_dia(clef) + step
    octave, li = divmod(d, 7)
    letter = LETTERS[li]
    midi = 12 * (octave + 1) + NAT[li] + key_alter(letter, fifths)
    return max(0, min(127, midi)), step


def step_of(pitch: int, spell_letter: str, spell_octave: int, clef: str) -> int:
    return dia_of(spell_letter, spell_octave) - bottom_dia(clef)


def y_of_step(box: StaffBox, step: int) -> float:
    return box.bottom - step * box.sp / 2


# ドラム譜: 位置 → 代表の楽器
DRUM_FROM_STEP = {-3: 35, -1: 36, 1: 36, 2: 41, 3: 45, 4: 38, 5: 47, 6: 48, 7: 51, 8: 42, 9: 49, 10: 49}


def drum_at(step: int) -> int:
    if step in DRUM_FROM_STEP:
        return DRUM_FROM_STEP[step]
    return 49 if step > 10 else 36
