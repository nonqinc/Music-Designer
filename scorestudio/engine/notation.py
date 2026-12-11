"""曲 → MusicXML（music21）→ 楽譜 SVG（Verovio）。"""
from __future__ import annotations

from pathlib import Path

from .model import Song, Track

QUANT = 0.25  # 16 分音符単位で整列


def _q(x: float) -> float:
    return round(x / QUANT) * QUANT


def song_to_stream(song: Song, include_drums: bool = True):
    from music21 import (stream, note, chord, meter, tempo, key, instrument as m21i,
                         clef, metadata)
    sc = stream.Score()
    sc.insert(0, metadata.Metadata(title=song.title))
    end = max(song.bar_length, _q(song.end_beat()))
    nbars = int(-(-end // song.bar_length))
    total = nbars * song.bar_length
    for idx, t in enumerate(song.tracks):
        if t.drum and not include_drums:
            continue
        p = stream.Part()
        p.id = f"P{idx}"
        p.partName = t.name
        inst = m21i.Instrument()
        inst.partName = t.name
        inst.instrumentName = t.display_instrument
        p.insert(0, inst)
        p.insert(0, meter.TimeSignature(f"{song.beats_per_bar}/{song.beat_unit}"))
        p.insert(0, key.KeySignature(int(song.key)))
        if idx == 0:
            p.insert(0, tempo.MetronomeMark(number=round(song.tempo)))
        if t.drum:
            p.insert(0, clef.PercussionClef())
        else:
            pitches = [n.pitch for n in t.notes]
            avg = sum(pitches) / len(pitches) if pitches else 60
            p.insert(0, clef.BassClef() if avg < 55 else clef.TrebleClef())
        # 同時発音をまとめる（開始位置ごと）
        groups: dict[float, list] = {}
        for n in t.notes:
            s = _q(n.start)
            ln = max(QUANT, _q(n.length))
            ln = min(ln, total - s)
            if ln <= 0:
                continue
            groups.setdefault(s, []).append((n.pitch, ln))
        starts = sorted(groups)
        for i, s in enumerate(starts):
            ln = min(l for _, l in groups[s])
            nxt = starts[i + 1] if i + 1 < len(starts) else total
            if t.drum:
                ln = min(max(ln, nxt - s), 1.0, song.bar_length - (s % song.bar_length))
            ln = min(ln, nxt - s)  # 次の音で切る（単声化）
            ps = sorted(set(pi for pi, _ in groups[s]))
            if t.drum:
                el = _drum_element(ps)
            else:
                objs = [_spell(x, song.key) for x in ps]
                el = note.Note(objs[0]) if len(objs) == 1 else chord.Chord(objs)
            el.quarterLength = ln
            if not t.drum:
                lyr = next((n.lyric for n in sorted(t.notes, key=lambda n: -n.pitch)
                            if _q(n.start) == s and n.lyric), "")
                if lyr:
                    el.addLyric(lyr)
            p.insert(s, el)
        p.makeRests(fillGaps=True, inPlace=True, timeRangeFromBarDuration=False)
        sc.insert(0, p)
    for p in sc.parts:
        hi = p.highestTime
        if hi < total:
            r = note.Rest(quarterLength=total - hi)
            p.insert(hi, r)
    sc = sc.makeNotation()
    for prt in sc.parts:
        try:
            prt.makeAccidentals(useKeySignature=True, overrideStatus=True,
                                cautionaryNotImmediateRepeat=False, inPlace=True)
        except Exception:
            pass
    return sc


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
    from music21 import note, percussion
    els = []
    seen = set()
    for p in pitches:
        pos, head = DRUM_POS.get(p, ("C5", "x"))
        if pos in seen:
            continue
        seen.add(pos)
        u = note.Unpitched(displayName=pos)
        u.notehead = head
        u.stemDirection = "up"
        els.append(u)
    if len(els) == 1:
        return els[0]
    return percussion.PercussionChord(els)


def _spell(midi: int, key_fifths: int):
    from music21 import pitch
    p = pitch.Pitch(midi=midi)
    if p.accidental is not None and p.accidental.name == "natural":
        p.accidental = None
    if key_fifths < 0 and p.accidental is not None and p.accidental.name == "sharp":
        p = p.getLowerEnharmonic()
    return p


def export_musicxml(song: Song, path: str | Path):
    sc = song_to_stream(song)
    sc.write("musicxml", fp=str(path))


def musicxml_string(song: Song) -> str:
    from music21.musicxml.m21ToXml import GeneralObjectExporter
    sc = song_to_stream(song)
    b = GeneralObjectExporter(sc).parse()
    return b.decode("utf-8")


def render_svg_pages(song: Song, width_px: int = 1400, scale: int = 40) -> list[str]:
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
        "pageWidth": int(width_px * 100 / scale),
        "pageHeight": 60000,
        "adjustPageHeight": True,
        "scale": scale,
        "breaks": "auto",
        "footer": "none",
        "header": "auto",
        "svgViewBox": True,
        "pageMarginLeft": 250,
        "pageMarginTop": 150,
    })
    xml = musicxml_string(song)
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


_SMUFL_TO_TEXT = {"\ue1d5": "\u2669", "\ue1d3": "\U0001D15E", "\ue1d7": "\u266a",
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
    size = max((float(x) for x in sizes), default=405.0)
    attrs = re.sub(r'\s*font-size="[^"]*"', "", attrs)
    if " x=" not in attrs:
        for a in ("x", "y", "text-anchor"):
            mm = re.search(rf'\s{a}="([^"]*)"', inner)
            if mm:
                attrs += f' {a}="{mm.group(1)}"'
    return (f'<text{attrs} font-size="{size:.0f}" stroke="none" '
            f'font-family="Yu Gothic UI, Meiryo, Noto Sans CJK JP, sans-serif">{content}</text>')
