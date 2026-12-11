"""写真・PDF の楽譜 → 曲データ（OMR：homr を使用）。

homr は五線を見つけて音符・拍子・調号を読み取り、MusicXML を出力する。
それを music21 で読み、Song に変換する。
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from .model import Note, Song, Track

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp", ".pdf")


def available() -> bool:
    try:
        import homr.main  # noqa: F401
        return True
    except Exception:
        return False


def _config():
    from homr.main import ProcessingConfig
    return ProcessingConfig(False, False, False, False, -1, False, False, False, False)


def read_musicxml(path: str) -> Song:
    """MusicXML → Song（パートごとに楽器トラック。休符は音符にならない）。"""
    from music21 import converter, chord, note, meter, key, tempo, instrument, stream
    sc = converter.parse(path)
    song = Song()
    song.title = Path(path).stem
    ts = sc.recurse().getElementsByClass(meter.TimeSignature)
    if len(ts):
        song.beats_per_bar, song.beat_unit = int(ts[0].numerator), int(ts[0].denominator)
    ks = sc.recurse().getElementsByClass(key.KeySignature)
    if len(ks):
        try:
            from .model import Song as _S  # noqa: F401
            k = ks[0].asKey()
            song.key = k.tonic.name.replace("-", "b") + ("m" if k.mode == "minor" else "")
        except Exception:
            pass
    mm = sc.recurse().getElementsByClass(tempo.MetronomeMark)
    if len(mm) and mm[0].number:
        song.tempo = int(round(mm[0].getQuarterBPM() or mm[0].number))
    song.tracks = []
    for i, part in enumerate(sc.parts if sc.parts else [sc]):
        part = part.stripTies()
        tr = Track(name=(part.partName or f"パート{i + 1}"), program=0)
        for el in part.recurse().notes:
            vel = 90
            if isinstance(el, chord.Chord):
                ps = [p.midi for p in el.pitches]
            elif isinstance(el, note.Note):
                ps = [el.pitch.midi]
            else:
                continue
            st = float(el.getOffsetInHierarchy(part))
            ln = float(el.duration.quarterLength) or 0.25
            for p in ps:
                tr.notes.append(Note(st, ln, int(p), vel))
        if tr.notes:
            tr.notes.sort(key=lambda n: (n.start, n.pitch))
            song.tracks.append(tr)
    return song


def _merge(songs: list[Song]) -> Song:
    """複数ページを前から順につなぐ（小節単位でずらす）。"""
    base = songs[0]
    bar = base.beats_per_bar * 4.0 / base.beat_unit
    end = lambda s_: max((n.start + n.length for t in s_.tracks for n in t.notes), default=0.0)
    off = 0.0
    for k, sg in enumerate(songs):
        if k:
            for j, t in enumerate(sg.tracks):
                if j >= len(base.tracks):
                    base.tracks.append(Track(name=t.name, program=0))
                base.tracks[j].notes += [Note(n.start + off, n.length, n.pitch, n.velocity) for n in t.notes]
        e = end(sg) if k else end(base)
        off += -(-e // bar) * bar if k else -(-e // bar) * bar
    return base


def recognize_files(paths: list[str], progress=None, cancel=None) -> Song:
    """複数の画像・PDF（ページ順）をまとめて 1 曲にする。"""
    songs = []
    for k, p in enumerate(paths):
        sub = (lambda f, k=k: progress((k + f) / len(paths))) if progress else None
        try:
            songs.append(recognize(p, sub, cancel))
        except RuntimeError:
            if len(paths) == 1:
                raise
    if not songs:
        raise RuntimeError("五線や音符を読み取れませんでした。楽譜全体が写っていて、明るくピントが合った画像を使ってください。")
    song = _merge(songs) if len(songs) > 1 else songs[0]
    song.title = Path(paths[0]).stem
    return song


def recognize(path: str, progress=None, cancel=None) -> Song:
    """画像または PDF から Song を作る。PDF は全ページ（最大 30 ページ）を読む。"""
    if not available():
        raise RuntimeError("楽譜を読む部品（homr）が入っていません。")
    from homr.main import process_image, NoStaffDetectedError
    from homr.music_xml_generator import XmlGeneratorArguments
    src = Path(path)
    tmp = Path(tempfile.mkdtemp(prefix="md_omr_"))
    try:
        img = tmp / ("page" + src.suffix.lower())
        shutil.copyfile(src, img)
        pages = [str(img)]
        if src.suffix.lower() == ".pdf":
            from homr.pdf_utils import render_pdf_to_image
            pages = render_pdf_to_image(str(img))[:30]
        songs = []
        from . import orient
        for i, pg in enumerate(pages):
            if cancel is not None and cancel.is_set():
                raise InterruptedError()
            if progress:
                progress(0.05 + 0.9 * i / len(pages))
            fixed = str(Path(pg).with_name(f"fixed_{i}.png"))
            try:
                orient.straighten_file(pg, fixed)      # 横向き・逆さま・傾きを直す
                pg = fixed
            except Exception:
                pass
            try:
                xml = process_image(pg, _config(), XmlGeneratorArguments())
            except NoStaffDetectedError:
                continue
            sg = read_musicxml(xml)
            if sg.tracks:
                songs.append(sg)
        if not songs:
            raise RuntimeError("五線や音符を読み取れませんでした。楽譜全体が写っていて、明るくピントが合った画像を使ってください。")
        song = _merge(songs) if len(songs) > 1 else songs[0]
        for j, t in enumerate(song.tracks):
            t.name = f"楽譜{j + 1}" if len(song.tracks) > 1 else "楽譜"
            t.notes.sort(key=lambda n: (n.start, n.pitch))
        song.title = src.stem
        if progress:
            progress(1.0)
        return song
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def render_score_png(song: Song, path: str, width: int = 1400) -> str:
    """曲の楽譜を画像にする（動作確認用。QtSvg で描く）。"""
    from PySide6.QtCore import QByteArray
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer
    from .notation import render_svg_pages, svg_for_qt
    svg = svg_for_qt(render_svg_pages(song, width)[0])
    r = QSvgRenderer(QByteArray(svg.encode() if isinstance(svg, str) else svg))
    sz = r.defaultSize()
    img = QImage(sz.width() * 2, sz.height() * 2, QImage.Format_RGB32)
    img.fill(QColor("white"))
    p = QPainter(img)
    r.render(p)
    p.end()
    img.save(path)
    return path
