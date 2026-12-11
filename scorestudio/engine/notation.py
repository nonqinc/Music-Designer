"""曲 → MusicXML（music21）→ 楽譜 SVG（Verovio）。"""
from __future__ import annotations

from pathlib import Path

from .model import Note, Song, Track

from fractions import Fraction

QUANT = 0.25  # （互換用）

# 音部記号: 名前 → (music21 クラス名, 第1線(一番下の線)の音 [音名, オクターブ])
CLEFS = {
    "treble": ("TrebleClef", ("E", 4)),
    "bass": ("BassClef", ("G", 2)),
    "alto": ("AltoClef", ("F", 3)),
    "tenor": ("TenorClef", ("D", 3)),
    "treble8": ("Treble8vbClef", ("E", 3)),
    "perc": ("PercussionClef", ("E", 4)),
}
CLEF_JA = {"auto": "自動", "treble": "ト音記号", "bass": "ヘ音記号", "grand": "大譜表（ピアノ）",
           "alto": "ハ音記号（アルト）", "tenor": "ハ音記号（テノール）", "treble8": "ト音記号8vb（ギター）"}


def key_of(ti: int, n: Note) -> tuple:
    """音符を見つけるための鍵（曲を複製しても同じ値になる）。"""
    return (ti, n.start, n.pitch, n.voice)


def nice(x: float) -> Fraction:
    """拍の値を、楽譜で書ける細かさ（2分割系・3分割系）にそろえる。"""
    for den in (1, 2, 4, 3, 6, 8, 12):
        c = Fraction(round(x * den), den)
        if abs(float(c) - x) <= 0.03:
            return c
    return min((Fraction(round(x * den), den) for den in (4, 6)), key=lambda c: abs(float(c) - x))


def _q(x: float) -> float:
    return float(nice(x))


def resolve_clef(t: Track) -> str:
    if t.drum:
        return "perc"
    if t.clef and t.clef != "auto":
        return t.clef
    if 0 <= t.program <= 7 and not t.voice:      # ピアノ系は大譜表
        return "grand"
    ps = [n.pitch for n in t.notes]
    avg = sum(ps) / len(ps) if ps else 64
    return "bass" if avg < 55 else "treble"


def staff_of(t: Track, n: Note, clef: str | None = None) -> int:
    """大譜表なら 1（上）/ 2（下）、それ以外は常に 1。"""
    if (clef or resolve_clef(t)) != "grand":
        return 1
    if n.staff in (1, 2):
        return n.staff
    return 1 if n.pitch >= 60 else 2


def staff_list(song: Song, include_drums: bool = True) -> list[tuple[int, int, str]]:
    """楽譜に並ぶ段の一覧: (トラック番号, 段(1/2), 音部記号)。"""
    res = []
    for i, t in enumerate(song.tracks):
        if t.drum and not include_drums:
            continue
        c = resolve_clef(t)
        if c == "grand":
            res += [(i, 1, "treble"), (i, 2, "bass")]
        else:
            res.append((i, 1, c))
    return res


def _make_clef(name: str):
    from music21 import clef
    return getattr(clef, CLEFS[name][0])()


def _voice_groups(notes: list[Note], song: Song, total: Fraction, drum: bool = False):
    """同じ声部の音符 → [(開始, 長さ, [音符…])]。和音はまとめ、次の音の頭で切る。"""
    bar = Fraction(song.bar_length).limit_denominator(48)
    groups: dict[Fraction, list] = {}
    for n in notes:
        s = nice(n.start)
        if s >= total or s < 0:
            continue
        groups.setdefault(s, []).append(n)
    starts = sorted(groups)
    res = []
    for i, s in enumerate(starts):
        nxt = starts[i + 1] if i + 1 < len(starts) else total
        ln = min(nice(n.start + n.length) - s for n in groups[s])
        # わずかな隙間（スタッカート気味の入力・録音）は、次の音か小節の終わりまでつなげる
        bar_end = (s // bar + 1) * bar
        target = min(nxt, bar_end) if s + ln <= bar_end else nxt
        gap = target - (s + ln)
        if 0 < gap < Fraction(1, 4) and gap <= ln / 4:
            ln = target - s
        if drum:     # ドラムは「次の音まで（最大 1 拍）」で書く
            ln = min(nxt - s, Fraction(1), (s // bar + 1) * bar - s)
        ln = max(Fraction(1, 24), min(ln, nxt - s, total - s))
        res.append((s, ln, groups[s]))
    return res


def _voice_stream(groups, song: Song, total: Fraction, drum: bool, hide_rests: bool):
    from music21 import stream, note, chord
    vs = stream.Stream()
    for s, ln, ns in groups:
        if drum:
            el = _drum_element(sorted(set(n.pitch for n in ns)))
            ln = min(ln, Fraction(1))
        else:
            objs = []
            for n in sorted(ns, key=lambda n: n.pitch):
                if any(o.midi == n.pitch for o in objs):
                    continue
                objs.append(_spell(n.pitch, song.key, n.spell))
            el = note.Note(objs[0]) if len(objs) == 1 else chord.Chord(objs)
            lyr = next((n.lyric for n in sorted(ns, key=lambda n: -n.pitch) if n.lyric), "")
            if lyr:
                el.addLyric(lyr)
        el.quarterLength = ln
        vs.insert(s, el)
    vs.makeRests(refStreamOrTimeRange=(0, total), fillGaps=True, inPlace=True, hideRests=hide_rests)
    return vs


def build_score(song: Song, include_drums: bool = True, extra_bars: int = 0):
    """楽譜（music21 Score）と、各音符・休符の ID → 曲データの対応表を作る。

    戻り値: (score, idmap, staffs)
      idmap[id] = {"kind": "note"|"rest", "track", "staff", "voice", "at", "len", "notes": [Note…], "pitch"}
    """
    from music21 import stream, meter, tempo, key, metadata, layout, note, chord, instrument as m21i
    sc = stream.Score()
    sc.insert(0, metadata.Metadata(title=song.title))
    bar = Fraction(song.bar_length).limit_denominator(48)
    end = max(Fraction(song.bar_length).limit_denominator(48),
              nice(max((n.start for t in song.tracks for n in t.notes), default=0)) + Fraction(1, 4),
              max((nice(n.end) for t in song.tracks for n in t.notes), default=Fraction(0)),
              max((nice(c.start) + Fraction(1) for c in song.chords), default=Fraction(0)))
    nbars = int(-(-end // bar)) + extra_bars
    total = nbars * bar
    staffs = staff_list(song, include_drums)
    idmap: dict[str, dict] = {}
    counter = [0]
    first = True
    grand_parts: dict[int, list] = {}
    chord_staff = next(((ti, st) for ti, st, c in staffs if c != "perc"), None) if song.chords else None
    for ti, st, cname in staffs:
        t = song.tracks[ti]
        tclef = resolve_clef(t)
        mine = [n for n in t.notes if staff_of(t, n, tclef) == st]
        voices = sorted(set(max(1, min(2, n.voice)) for n in mine) | {1})
        measured = []
        for v in voices:
            g = _voice_groups([n for n in mine if max(1, min(2, n.voice)) == v], song, total, t.drum)
            vs = _voice_stream(g, song, total, t.drum, hide_rests=(v == 2))
            vs.insert(0, meter.TimeSignature(f"{song.beats_per_bar}/{song.beat_unit}"))
            vs.insert(0, key.KeySignature(int(song.key)))
            vs.insert(0, _make_clef(cname))
            measured.append((v, vs.makeNotation()))
        part = stream.PartStaff() if tclef == "grand" else stream.Part()
        part.id = f"P{ti}_{st}"
        part.partName = t.name
        inst = m21i.Instrument()
        inst.partName = t.name
        inst.instrumentName = t.display_instrument
        part.insert(0, inst)
        if len(measured) == 1:
            ms = list(measured[0][1].getElementsByClass(stream.Measure))
            for m in ms:
                part.append(m)
        else:
            base = list(measured[0][1].getElementsByClass(stream.Measure))
            others = {v: list(p.getElementsByClass(stream.Measure)) for v, p in measured[1:]}
            for k, m in enumerate(base):
                nm = stream.Measure(number=m.number)
                for el in list(m.getElementsByClass(["Clef", "KeySignature", "TimeSignature"])):
                    nm.insert(el.offset, el)
                for v, src in [(1, m)] + [(v, others[v][k]) for v in others if k < len(others[v])]:
                    vo = stream.Voice(id=str(v))
                    for el in list(src.notesAndRests):
                        if v == 1:
                            el.stemDirection = "up"
                        else:
                            el.stemDirection = "down"
                        vo.insert(el.offset, el)
                    nm.insert(0, vo)
                part.append(nm)
        if first:
            ms = part.getElementsByClass(stream.Measure)
            if ms:
                ms[0].insert(0, tempo.MetronomeMark(number=round(song.tempo)))
            first = False
        try:
            part.makeAccidentals(useKeySignature=True, overrideStatus=True,
                                 cautionaryNotImmediateRepeat=False, inPlace=True)
        except Exception:
            pass
        for m in part.getElementsByClass(stream.Measure):
            try:
                if m.voices:
                    for vo in m.voices:
                        vo.makeAccidentals(useKeySignature=part.keySignature or True, inPlace=True,
                                           overrideStatus=True, cautionaryNotImmediateRepeat=False)
            except Exception:
                pass
        if chord_staff is not None and (ti, st) == chord_staff:
            _insert_chords(part, song)
        _assign_ids(part, t, ti, st, tclef, idmap, counter)
        sc.insert(0, part)
        if tclef == "grand":
            grand_parts.setdefault(ti, []).append(part)
    for ti, parts in grand_parts.items():
        sc.insert(0, layout.StaffGroup(parts, name=song.tracks[ti].name, symbol="brace", barTogether=True))
    return sc, idmap, staffs


def chord_symbol(name: str):
    """コード名 → music21 の ChordSymbol（表記は入力どおりに表示）。"""
    from music21 import harmony
    from . import chords as C
    p = C.parse(name)
    if not p:
        return None
    root, q, bass = p
    fig_q = {"maj7": "maj7", "m7-5": "m7b5", "mM7": "mM7", "aug": "+", "aug7": "+7", "69": "6/9",
             "madd9": "madd9", "maj9": "maj9", "maj13": "maj13", "5": "power"}.get(q, q)
    rn = name.split("/")[0]
    root_txt = rn[:2] if len(rn) > 1 and rn[1] in "#b♯♭" else rn[:1]
    fig = root_txt.replace("♯", "#").replace("♭", "b").replace("b", "-") if len(root_txt) > 1 else root_txt
    fig = fig.upper()[0] + fig[1:]
    try:
        cs = harmony.ChordSymbol(fig + fig_q)
    except Exception:
        try:
            cs = harmony.ChordSymbol(fig)
        except Exception:
            return None
    if bass is not None:
        try:
            b = name.split("/")[-1].replace("b", "-")
            cs.bass(b[0].upper() + b[1:])
        except Exception:
            pass
    suffix = rn[len(root_txt):]
    cs.chordKindStr = suffix
    return cs


def _insert_chords(part, song: Song):
    from music21 import stream
    ms = list(part.getElementsByClass(stream.Measure))
    if not ms:
        return
    for c in song.chords:
        cs = chord_symbol(c.name)
        if cs is None:
            continue
        st = nice(c.start)
        m = next((m for m in ms if Fraction(m.offset).limit_denominator(96) <= st <
                  Fraction(m.offset).limit_denominator(96) + Fraction(m.barDuration.quarterLength).limit_denominator(96)),
                 None)
        if m is None:
            continue
        cs.quarterLength = 0
        m.insert(float(st - Fraction(m.offset).limit_denominator(96)), cs)


def _assign_ids(part, t: Track, ti: int, st: int, tclef: str, idmap: dict, counter: list):
    from music21 import stream, chord, note
    eps = Fraction(1, 96)
    cand = [n for n in t.notes if staff_of(t, n, tclef) == st]
    q = [(n, nice(n.start), max(nice(n.end), nice(n.start) + Fraction(1, 24))) for n in cand]
    for m in part.getElementsByClass(stream.Measure):
        mo = Fraction(m.offset).limit_denominator(96)
        conts = [(int(v.id) if str(v.id).isdigit() else 1, v) for v in m.voices] if m.voices else [(1, m)]
        for v, c in conts:
            for el in c.notesAndRests:
                if el.classSet & {"Harmony", "ChordSymbol"}:
                    continue
                at = mo + Fraction(el.offset).limit_denominator(96)
                ln = Fraction(el.quarterLength).limit_denominator(96)
                counter[0] += 1
                eid = f"e{counter[0]}"
                el.id = eid
                if el.isRest:
                    idmap[eid] = {"kind": "rest", "track": ti, "staff": st, "voice": v, "at": at, "len": ln,
                                  "notes": [], "pitch": None}
                    continue
                subs = list(el.notes) if isinstance(el, chord.Chord) else [el]
                hit = [n for n, s, e in q if max(1, min(2, n.voice)) == v and s <= at + eps and at + eps < e]
                allnotes = []
                for j, sub in enumerate(subs):
                    if t.drum:
                        pos = sub.nameWithOctave
                        ns = [n for n in hit if DRUM_POS.get(n.pitch, ("C5", "x"))[0] == pos] or hit
                        pitch = ns[0].pitch if ns else None
                    else:
                        pitch = sub.pitch.midi
                        ns = [n for n in hit if n.pitch == pitch]
                    sid = f"{eid}c{j}" if len(subs) > 1 else eid
                    if len(subs) > 1:
                        sub.id = sid
                    idmap[sid] = {"kind": "note", "track": ti, "staff": st, "voice": v, "at": at, "len": ln,
                                  "notes": ns, "pitch": pitch, "tied": bool(el.tie and el.tie.type != "start"),
                                  "keys": [key_of(ti, n) for n in ns]}
                    allnotes += ns
                if len(subs) > 1:
                    idmap[eid] = {"kind": "chord", "track": ti, "staff": st, "voice": v, "at": at, "len": ln,
                                  "notes": allnotes, "pitch": None, "keys": [key_of(ti, n) for n in allnotes]}


def song_to_stream(song: Song, include_drums: bool = True):
    return build_score(song, include_drums)[0]


# ドラム譜の位置（GM ノート → 五線上の表示位置, 符頭）
DRUM_POS = {
    35: ("F4", "normal"), 36: ("F4", "normal"), 37: ("C5", "x"), 38: ("C5", "normal"),
    40: ("C5", "normal"), 39: ("C5", "x"), 41: ("A4", "normal"), 43: ("A4", "normal"),
    45: ("D5", "normal"), 47: ("D5", "normal"), 48: ("E5", "normal"), 50: ("E5", "normal"),
    42: ("G5", "x"), 44: ("D4", "x"), 46: ("G5", "circle-x"), 49: ("A5", "x"),
    57: ("A5", "x"), 51: ("F5", "x"), 59: ("F5", "x"), 53: ("F5", "diamond"),
    52: ("A5", "x"), 55: ("A5", "x"), 54: ("E5", "x"), 56: ("E5", "triangle"),
}


def _drum_element(pitches):
    """ドラムは「五線上の位置に置いた音符＋×などの符頭」で表す（ID を保てるため）。"""
    from music21 import note, chord
    els = []
    seen = set()
    for p in sorted(pitches):
        pos, head = DRUM_POS.get(p, ("C5", "x"))
        if pos in seen:
            continue
        seen.add(pos)
        n = note.Note(pos)
        n.notehead = head
        n.stemDirection = "up"
        els.append(n)
    if len(els) == 1:
        return els[0]
    c = chord.Chord(els)
    for sub, e in zip(c.notes, els):
        sub.notehead = e.notehead
    c.stemDirection = "up"
    return c


def _spell(midi: int, key_fifths: int, pref: int = 0):
    """MIDI 番号 → 音名。pref: 1=♯, -1=♭, 0=調号に合わせる。"""
    from music21 import pitch
    p = pitch.Pitch(midi=midi)
    if p.accidental is not None and p.accidental.name == "natural":
        p.accidental = None
    want_flat = pref < 0 or (pref == 0 and key_fifths < 0)
    acc = p.accidental.name if p.accidental is not None else ""
    if want_flat and acc == "sharp":
        p = p.getEnharmonic()
    elif pref > 0 and acc == "flat":
        p = p.getEnharmonic()
    return p


def export_musicxml(song: Song, path: str | Path):
    sc = song_to_stream(song)
    sc.write("musicxml", fp=str(path))


def musicxml_string(song: Song, sc=None) -> str:
    from music21.musicxml.m21ToXml import GeneralObjectExporter
    sc = sc if sc is not None else song_to_stream(song)
    b = GeneralObjectExporter(sc).parse().decode("utf-8")
    import re
    # コード名は入力どおりの表記（kind の text）で出す。度数の付け足し表示は二重になるので外す
    return re.sub(r"\s*<degree>.*?</degree>", "", b, flags=re.S)


def render_editor(song: Song, width_px: int = 1400, scale: int = 40, extra_bars: int = 2):
    """編集画面用: (Verovio の生 SVG ページ, idmap, staffs)。"""
    sc, idmap, staffs = build_score(song, True, extra_bars)
    return _verovio_pages(musicxml_string(song, sc), width_px, scale), idmap, staffs


def render_svg_pages(song: Song, width_px: int = 1400, scale: int = 40) -> list[str]:
    return _verovio_pages(musicxml_string(song), width_px, scale)


PRINT_SIZES = {"small": 32, "normal": 40, "large": 50}


def render_print_pages(song: Song, track: int | None = None, size: str = "normal",
                       landscape: bool = False) -> list[str]:
    """印刷用（A4）の楽譜ページ。track を指定するとその楽器だけ（パート譜）。"""
    s = song
    if track is not None:
        s = song.clone()
        s.tracks = [s.tracks[track]]
        s.title = f"{song.title}（{song.tracks[track].name}）"
    scale = PRINT_SIZES.get(size, 40)
    w, h = (2970, 2100) if landscape else (2100, 2970)
    # A4 = 210×297mm。Verovio の単位(0.1mm)を scale で割り戻すと、紙 1 枚に入る量が決まる
    opts = {"pageWidth": int(w * 100 / scale * 0.5), "pageHeight": int(h * 100 / scale * 0.5),
            "adjustPageHeight": False, "footer": "none", "header": "auto",
            "pageMarginLeft": 150, "pageMarginRight": 150, "pageMarginTop": 120, "pageMarginBottom": 120,
            "justifyVertically": False, "mnumInterval": 0}
    sc, _, _ = build_score(s, True, 0)
    return _verovio_pages(musicxml_string(s, sc), 0, scale, opts)


def _verovio_pages(xml: str, width_px: int, scale: int, extra: dict | None = None) -> list[str]:
    import os
    import sys
    import verovio
    tk = verovio.toolkit(False)
    for d in (os.path.join(getattr(sys, "_MEIPASS", ""), "verovio", "data"),
              os.path.join(os.path.dirname(verovio.__file__), "data")):
        if os.path.isdir(d):
            tk.setResourcePath(d)
            break
    tk.setOptions({
        "pageWidth": int(width_px * 100 / scale) if width_px else 2100,
        "pageHeight": 60000,
        "adjustPageHeight": True,
        "scale": scale,
        "breaks": "auto",
        "footer": "none",
        "header": "auto",
        "svgViewBox": True,
        "pageMarginLeft": 250,
        "pageMarginTop": 150,
        "condense": "none",
        "mnumInterval": 1,
        **(extra or {}),
    })
    if not tk.loadData(xml):
        raise RuntimeError("楽譜を生成できませんでした")
    return [tk.renderToSVG(i + 1) for i in range(tk.getPageCount())]


def svg_for_qt(svg: str, color: str = "#111111") -> str:
    """Verovio の SVG を QtSvg（SVG Tiny）で描ける形に変換する。"""
    import re
    m_outer = re.search(r'<svg[^>]*viewBox="0 0 ([\d.]+) ([\d.]+)"', svg)
    m_inner = re.search(r'<svg class="definition-scale"[^>]*viewBox="0 0 ([\d.]+) ([\d.]+)"[^>]*>', svg)
    if m_outer and m_inner:
        ow, oh = float(m_outer.group(1)), float(m_outer.group(2))
        iw, ih = float(m_inner.group(1)), float(m_inner.group(2))
        g = f'<g transform="scale({ow / iw:.6f},{oh / ih:.6f})" fill="{color}" stroke="{color}">'
        svg = svg[:m_inner.start()] + g + svg[m_inner.end():]
        # 内側の </svg>（最後から 2 番目）を </g> に
        last = svg.rfind("</svg>")
        inner_close = svg.rfind("</svg>", 0, last)
        if inner_close >= 0:
            svg = svg[:inner_close] + "</g>" + svg[inner_close + 6:]
    svg = re.sub(r"<style[^>]*>.*?</style>", "", svg, flags=re.S)
    svg = svg.replace(' font-size="0px"', "")
    svg = re.sub(r"<title[^>]*>.*?</title>", "", svg, flags=re.S)
    svg = re.sub(r'<g [^>]*class="[^"]*placeholder[^"]*"[^>]*>.*?</g>', "", svg, flags=re.S)
    svg = re.sub(r"<text([^>]*)>(.*?)</text>", _flatten_text, svg, flags=re.S)
    return svg


_SMUFL_TO_TEXT = {"\uea64": "\u266d", "\uea66": "\u266f", "\uea65": "\u266e", "\ue260": "\u266d", "\ue262": "\u266f", "\ue261": "\u266e",
                  "\ue263": "x", "\ue264": "\u266d\u266d", "\ue870": "\u00f8", "\ue871": "\u00b0",
                  "\ue1d5": "\u2669", "\ue1d3": "\U0001D15E", "\ue1d7": "\u266a",
                  "\ue1e7": ".", "\ue1d2": "\U0001D15D"}


def _flatten_text(m):
    import re
    attrs, inner = m.group(1), m.group(2)
    sizes = re.findall(r'font-size="([\d.]+)px"', inner)
    content = re.sub(r"<[^>]+>", "", inner)
    content = re.sub(r"\s+", " ", content).strip()
    for k, v in _SMUFL_TO_TEXT.items():
        content = content.replace(k, v)
    content = "".join("\u2669" if 0xE000 <= ord(ch) <= 0xF8FF else ch for ch in content)
    if not content:
        return ""
    big = [float(x) for x in sizes]
    # 和音記号の ♯♭ は音楽フォント用に大きい指定になっているので、文字の大きさに合わせる
    size = min(big) if len(set(big)) > 1 and any(ch in content for ch in "\u266d\u266f\u266e") else max(big, default=405.0)
    attrs = re.sub(r'\s*font-size="[^"]*"', "", attrs)
    if " x=" not in attrs:
        for a in ("x", "y", "text-anchor"):
            mm = re.search(rf'\s{a}="([^"]*)"', inner)
            if mm:
                attrs += f' {a}="{mm.group(1)}"'
    return (f'<text{attrs} font-size="{size:.0f}" stroke="none" '
            f'font-family="Yu Gothic UI, Meiryo, Noto Sans CJK JP, sans-serif">{content}</text>')
