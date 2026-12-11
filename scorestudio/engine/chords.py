"""コード（和音記号）の読み取り・候補・自動判定・伴奏づくり。

ポピュラー音楽の書き方（C, Am7, G/B, F#m7-5, Csus4, C7(9), Cadd9, Cmaj7 / CM7 / C△7 …）に対応。
"""
from __future__ import annotations

import re

from .model import Chord, Note, Song, Track

NOTE_PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
SHARP_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
FLAT_NAMES = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]

# 種類 → (根音からの半音, 表記)
QUALITIES: list[tuple[str, tuple[int, ...]]] = [
    ("maj13", (0, 4, 7, 11, 14, 21)), ("maj9", (0, 4, 7, 11, 14)), ("maj7", (0, 4, 7, 11)),
    ("m7-5", (0, 3, 6, 10)), ("mM7", (0, 3, 7, 11)), ("m13", (0, 3, 7, 10, 14, 21)),
    ("m11", (0, 3, 7, 10, 14, 17)), ("m9", (0, 3, 7, 10, 14)), ("m7", (0, 3, 7, 10)), ("m6", (0, 3, 7, 9)),
    ("madd9", (0, 3, 7, 14)), ("m", (0, 3, 7)),
    ("dim7", (0, 3, 6, 9)), ("dim", (0, 3, 6)), ("aug7", (0, 4, 8, 10)), ("aug", (0, 4, 8)),
    ("7sus4", (0, 5, 7, 10)), ("sus4", (0, 5, 7)), ("sus2", (0, 2, 7)),
    ("13", (0, 4, 7, 10, 14, 21)), ("11", (0, 4, 7, 10, 14, 17)), ("9", (0, 4, 7, 10, 14)),
    ("7", (0, 4, 7, 10)), ("69", (0, 4, 7, 9, 14)), ("6", (0, 4, 7, 9)), ("add9", (0, 4, 7, 14)),
    ("5", (0, 7)), ("", (0, 4, 7)),
]
QUAL = dict(QUALITIES)
# 別表記 → 正規の表記
ALIASES = [
    ("M13", "maj13"), ("△13", "maj13"), ("M9", "maj9"), ("△9", "maj9"),
    ("maj7", "maj7"), ("Maj7", "maj7"), ("M7", "maj7"), ("△7", "maj7"), ("△", "maj7"),
    ("mmaj7", "mM7"), ("m(maj7)", "mM7"), ("mM7", "mM7"), ("m△7", "mM7"),
    ("m7b5", "m7-5"), ("m7(b5)", "m7-5"), ("m7(-5)", "m7-5"), ("ø7", "m7-5"), ("ø", "m7-5"), ("m7-5", "m7-5"),
    ("min7", "m7"), ("mi7", "m7"), ("-7", "m7"), ("min", "m"), ("mi", "m"), ("-", "m"),
    ("o7", "dim7"), ("°7", "dim7"), ("dim7", "dim7"), ("o", "dim"), ("°", "dim"), ("dim", "dim"),
    ("+7", "aug7"), ("7#5", "aug7"), ("7(#5)", "aug7"), ("aug7", "aug7"), ("+", "aug"), ("aug", "aug"),
    ("7sus4", "7sus4"), ("sus4", "sus4"), ("sus", "sus4"), ("sus2", "sus2"),
    ("7(9)", "9"), ("add9", "add9"), ("add2", "add9"), ("6/9", "69"), ("69", "69"), ("6(9)", "69"),
    ("m(add9)", "madd9"), ("madd9", "madd9"),
]


def _norm_quality(q: str) -> str | None:
    q = q.replace(" ", "")
    if q in QUAL:
        return q
    for a, b in ALIASES:
        if q == a:
            return b
    # 例: "m7(9)" → m9, "7(13)" → 13
    m = re.fullmatch(r"(m?)7\((9|11|13)\)", q)
    if m:
        return m.group(1) + m.group(2)
    return None


def parse(name: str) -> tuple[int, str, int | None] | None:
    """コード名 → (根音の音名番号 0-11, 種類, 分数コードのベース音番号 or None)。読めなければ None。"""
    s = (name or "").strip().replace("♯", "#").replace("♭", "b").replace("（", "(").replace("）", ")")
    s = s.replace("Ｍ", "M").replace("ｍ", "m")
    m = re.fullmatch(r"([A-Ga-g])([#b]?)(.*?)(?:/([A-Ga-g])([#b]?))?", s)
    if not m:
        return None
    root = (NOTE_PC[m.group(1).upper()] + {"#": 1, "b": -1, "": 0}[m.group(2)]) % 12
    q = _norm_quality(m.group(3))
    if q is None:
        return None
    bass = None
    if m.group(4):
        bass = (NOTE_PC[m.group(4).upper()] + {"#": 1, "b": -1, "": 0}[m.group(5)]) % 12
    return root, q, bass


def is_valid(name: str) -> bool:
    return parse(name) is not None


def pitch_classes(name: str) -> list[int]:
    p = parse(name)
    if not p:
        return []
    root, q, bass = p
    pcs = [(root + i) % 12 for i in QUAL[q]]
    return pcs


def note_name(pc: int, key_fifths: int = 0) -> str:
    return (FLAT_NAMES if key_fifths < 0 else SHARP_NAMES)[pc % 12]


def format_name(root: int, q: str, bass: int | None = None, key_fifths: int = 0) -> str:
    s = note_name(root, key_fifths) + q
    if bass is not None and bass != root:
        s += "/" + note_name(bass, key_fifths)
    return s


def normalize(name: str, key_fifths: int = 0) -> str:
    """表記をそろえる（入力ゆれ対策）。読めなければそのまま返す。"""
    p = parse(name)
    if not p:
        return name.strip()
    root, q, bass = p
    # 入力に ♭/♯ が明示されていればそれを尊重
    flat = "b" in name[1:2] or (key_fifths < 0 and "#" not in name[1:2])
    s = (FLAT_NAMES if flat else SHARP_NAMES)[root] + q
    if bass is not None and bass != root:
        bn = name.split("/")[-1]
        s += "/" + (FLAT_NAMES if "b" in bn[1:2] or (key_fifths < 0 and "#" not in bn[1:2]) else SHARP_NAMES)[bass]
    return s


# ---------------- 調に合うコード（候補ボタン用） ----------------
MAJOR_SCALE = [0, 2, 4, 5, 7, 9, 11]


def key_tonic(fifths: int) -> int:
    return (fifths * 7) % 12


def diatonic(fifths: int, sevenths: bool = False) -> list[str]:
    """長調のダイアトニックコード（I〜VII）。"""
    t = key_tonic(fifths)
    tri = ["", "m", "m", "", "", "m", "dim"]
    sev = ["maj7", "m7", "m7", "maj7", "7", "m7", "m7-5"]
    return [note_name((t + MAJOR_SCALE[i]) % 12, fifths) + (sev if sevenths else tri)[i] for i in range(7)]


def suggestions(fifths: int) -> list[str]:
    """よく使うコード：ダイアトニック＋定番の借用・セカンダリー。"""
    t = key_tonic(fifths)
    nm = lambda iv, q: note_name((t + iv) % 12, fifths) + q
    fl = lambda iv, q: FLAT_NAMES[(t + iv) % 12] + q          # ♭Ⅶ・♭Ⅵ は ♭ で書く
    base = diatonic(fifths) + diatonic(fifths, True)
    extra = [nm(2, "7"), nm(4, "7"), nm(9, "7"), nm(5, "m"), fl(10, ""), fl(8, ""), nm(7, "sus4"), nm(0, "add9")]
    out = []
    for c in base + extra:
        if c not in out:
            out.append(c)
    return out


# ---------------- 自動判定 ----------------
def _templates():
    res = []
    for q in ("", "m", "7", "maj7", "m7", "dim", "sus4", "m7-5", "aug"):
        iv = QUAL[q]
        for r in range(12):
            res.append((r, q, {(r + i) % 12 for i in iv}))
    return res


_TPL = None


def detect(song: Song, step: float | None = None, tracks: list[int] | None = None) -> list[Chord]:
    """曲の音からコードを推定する（小節ごと、変化が多ければ半小節ごと）。"""
    global _TPL
    if _TPL is None:
        _TPL = _templates()
    bar = song.bar_length
    step = step or bar
    use = [t for i, t in enumerate(song.tracks) if not t.drum and (tracks is None or i in tracks)]
    end = max((n.end for t in use for n in t.notes), default=0.0)
    diat = set((key_tonic(song.key) + i) % 12 for i in MAJOR_SCALE)
    out: list[Chord] = []
    t0 = 0.0
    while t0 < end - 1e-6:
        halves = [(t0, t0 + step)]
        if step >= bar and bar >= 4:
            halves = [(t0, t0 + bar / 2), (t0 + bar / 2, t0 + bar)]
        found = []
        for a, b in halves:
            w = [0.0] * 12
            low, lowp = None, 999
            for t in use:
                for n in t.notes:
                    o = min(b, n.end) - max(a, n.start)
                    if o <= 0:
                        continue
                    wt = o * (1.5 if n.start >= a - 1e-6 else 1.0)
                    w[n.pitch % 12] += wt
                    if n.pitch < lowp:
                        lowp, low = n.pitch, n.pitch % 12
            if sum(w) == 0:
                found.append(None)
                continue
            if low is not None:
                w[low] += sum(w) * 0.25
            best, bs = None, -1e9
            for r, q, pcs in _TPL:
                score = sum(w[p] for p in pcs) - 0.6 * sum(w[p] for p in range(12) if p not in pcs)
                score -= 0.08 * sum(w) * (len(pcs) - 3)        # 和音が多いほど少し不利（単純な方を選ぶ）
                if r in diat:
                    score += 0.05 * sum(w)
                if q in ("", "m") and r == low:
                    score += 0.05 * sum(w)
                if score > bs:
                    best, bs = (r, q, low), score
            r, q, low = best
            found.append(format_name(r, q, low if low not in (None, r) and low in {(r + i) % 12 for i in QUAL[q]} else None,
                                     song.key))
        # 半小節の 2 つが同じなら 1 つにまとめる
        if len(found) == 2 and found[0] == found[1]:
            found = [found[0]]
            halves = [(t0, t0 + bar)]
        for (a, _), name in zip(halves, found):
            if name and (not out or out[-1].name != name):
                out.append(Chord(round(a, 4), name))
        t0 += step
    return out


# ---------------- 伴奏づくり ----------------
PATTERNS = {
    "block": "全音符（ジャーン）",
    "quarter": "4分音符で刻む",
    "eighth": "8ビート",
    "arpeggio": "アルペジオ（分散和音）",
    "waltz": "ワルツ（ズン・チャッ・チャッ）",
    "stroke": "ギターストローク風",
}


def voicing(name: str, center: int = 62) -> list[int]:
    """コードを中音域の密集配置にする（ルートは省かない）。"""
    pcs = pitch_classes(name)
    if not pcs:
        return []
    pcs = pcs[:4] if len(pcs) > 4 else pcs
    out = []
    for pc in pcs:
        p = pc + 12 * ((center - 6 - pc) // 12 + 1)
        while p < center - 6:
            p += 12
        while p > center + 7:
            p -= 12
        out.append(p)
    return sorted(set(out))


def bass_note(name: str, low: int = 36) -> int | None:
    p = parse(name)
    if not p:
        return None
    root, q, bass = p
    pc = bass if bass is not None else root
    n = pc + low - (low % 12)
    if n < low:
        n += 12
    return n


def segments(song: Song, end: float | None = None) -> list[tuple[float, float, str]]:
    cs = sorted(song.chords, key=lambda c: c.start)
    if not cs:
        return []
    if end is None:
        end = max(song.end_beat(), cs[-1].start + song.bar_length)
        end = -(-end // song.bar_length) * song.bar_length
    res = []
    for i, c in enumerate(cs):
        nxt = cs[i + 1].start if i + 1 < len(cs) else end
        if nxt > c.start and is_valid(c.name):
            res.append((c.start, nxt, c.name))
    return res


def accompaniment(song: Song, pattern: str = "block", with_bass: bool = True,
                  center: int = 62) -> tuple[list[Note], list[Note]]:
    """コードから (和音パートの音符, ベースの音符) を作る。"""
    chords_out, bass_out = [], []
    beat = 4.0 / song.beat_unit
    bar = song.bar_length
    for a, b, name in segments(song):
        vs = voicing(name, center)
        bn = bass_note(name)
        if not vs:
            continue
        t = a
        if pattern == "block":
            hits = [(a, b - a, 80)]
        elif pattern == "quarter":
            hits = [(x, beat * 0.9, 80 if (x - a) % bar == 0 else 68) for x in _frange(a, b, beat)]
        elif pattern == "eighth":
            hits = [(x, 0.45, 78 if (x % 1.0) == 0 else 62) for x in _frange(a, b, 0.5)]
        elif pattern == "waltz":
            hits = [(x, beat * 0.9, 70) for x in _frange(a, b, beat) if round((x % bar) / beat) % song.beats_per_bar != 0]
        elif pattern == "stroke":
            hits = []
            for x in _frange(a, b, 0.5):
                pos = round((x % bar) / 0.5)
                if pos % 8 in (0, 3, 4, 6, 7):
                    hits.append((x, 0.45, 82 if pos % 4 == 0 else 64))
        else:   # arpeggio
            seq = vs + [vs[1] + 12 if len(vs) > 1 else vs[0] + 12] + vs[1:][::-1]
            for k, x in enumerate(_frange(a, b, 0.5)):
                p = seq[k % len(seq)]
                chords_out.append(Note(round(x, 4), round(min(0.95, b - x), 4), p, 70 if k % 4 else 82))
            hits = []
        for x, ln, vel in hits:
            for p in vs:
                if pattern == "stroke":   # ストロークは少しずつずらす
                    off = vs.index(p) * 0.02
                    chords_out.append(Note(round(x + off, 4), round(max(0.1, min(ln, b - x) - off), 4), p, vel))
                else:
                    chords_out.append(Note(round(x, 4), round(min(ln, b - x), 4), p, vel))
        if with_bass and bn is not None:
            if pattern in ("block",):
                bass_out.append(Note(a, b - a, bn, 92))
            elif pattern == "waltz":
                for x in _frange(a, b, bar):
                    bass_out.append(Note(x, round(min(beat * 0.95, b - x), 4), bn, 95))
            else:
                for x in _frange(a, b, beat * 2 if bar >= 4 else beat):
                    bass_out.append(Note(round(x, 4), round(min(beat * 1.9 if bar >= 4 else beat * 0.95, b - x), 4), bn, 92))
    return chords_out, bass_out


def _frange(a: float, b: float, step: float):
    x = a
    while x < b - 1e-6:
        yield round(x, 4)
        x += step
