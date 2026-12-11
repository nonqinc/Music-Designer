"""コード・印刷/PDF・写真の向き補正・スキャナ・6パート分離と楽器の聞き分け。"""
import os

import numpy as np
import pytest

from scorestudio.config import Settings
from scorestudio.engine import chords as C
from scorestudio.engine.model import Chord, Note, Song, Track, demo_song

SF = Settings().resolve_soundfont()


# ---------------- コード ----------------
@pytest.mark.parametrize("name,pcs", [("C", [0, 4, 7]), ("Am7", [9, 0, 4, 7]), ("G/B", [7, 11, 2]),
                                      ("F#m7-5", [6, 9, 0, 4]), ("Bbmaj7", [10, 2, 5, 9]), ("CM7", [0, 4, 7, 11]),
                                      ("Dm7(b5)", [2, 5, 8, 0]), ("Esus4", [4, 9, 11]), ("C7(9)", [0, 4, 7, 10, 2])])
def test_parse(name, pcs):
    assert C.pitch_classes(name) == pcs


def test_invalid_and_suggestions():
    assert not C.is_valid("H7") and not C.is_valid("")
    assert C.diatonic(0) == ["C", "Dm", "Em", "F", "G", "Am", "Bdim"]
    assert C.diatonic(-1)[3] == "Bb"
    sug = C.suggestions(0)
    assert "Bb" in sug and "A#" not in sug


def test_detect_and_accompaniment():
    s = demo_song()
    assert [(c.start, c.name) for c in C.detect(s)] == [(0.0, "C"), (4.0, "F"), (8.0, "C"), (12.0, "G")]
    s.chords = C.detect(s)
    for pat in C.PATTERNS:
        ch, bs = C.accompaniment(s, pat)
        assert ch and bs
        assert max(n.end for n in ch) <= 16.0 + 1e-6          # コードの終わりを越えない
        for n in ch:
            seg = next(c for c in reversed(s.chords) if c.start <= n.start + 1e-6)
            assert n.pitch % 12 in C.pitch_classes(seg.name)


def test_chords_saved_midi_and_ai(tmp_path):
    from scorestudio.engine import export as ex, ai
    s = demo_song()
    s.chords = [Chord(0, "C"), Chord(4, "Am7")]
    s2 = Song.from_dict(s.to_dict())
    assert [(c.start, c.name) for c in s2.chords] == [(0, "C"), (4, "Am7")]
    p = tmp_path / "c.mid"
    ex.export_midi(s, p)
    assert [(c.start, c.name) for c in ex.import_midi(p).chords] == [(0.0, "C"), (4.0, "Am7")]
    log, errs = ai.apply_actions(s2, [{"type": "set_chords", "chords": [[0, "F"], [2, "Gsus4"], [4, "??"]]}])[:2] \
        if len(ai.apply_actions(s2.clone(), [])) >= 2 else (None, None)
    assert [(c.start, c.name) for c in s2.chords] == [(0, "F"), (2, "Gsus4")]
    assert "set_chords" in ai.SYSTEM_PROMPT and ai.song_context(s2)["chords"][0] == [0, "F"]


def test_chord_symbols_in_score():
    from scorestudio.engine import notation as N
    s = demo_song()
    s.chords = [Chord(0, "C"), Chord(4, "F#m7-5"), Chord(8, "Bb/D")]
    xml = N.musicxml_string(s, N.build_score(s)[0])
    assert xml.count("<harmony") == 3 and "<degree>" not in xml
    svg = N.render_svg_pages(s, 1400)[0]
    assert svg.count('class="harm"') == 3
    q = N.svg_for_qt(svg)
    assert "♯" in q and "♭" in q              # ♯ ♭ が文字として出る


# ---------------- 印刷・PDF ----------------
@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_pdf_outputs(app, tmp_path):
    from scorestudio.gui import printing as P
    s = demo_song()
    s.chords = C.detect(s)
    for kind, track in (("score", None), ("part", 0), ("chart", None)):
        svgs = P.make_svgs(s, kind, track, "normal", False)
        out = tmp_path / f"{kind}.pdf"
        n = P.write_pdf(str(out), s, kind, svgs)
        data = out.read_bytes()
        assert n >= 1 and data.startswith(b"%PDF") and data.count(b"/Type /Page") >= n + 0


def test_print_page_aspect_is_a4():
    import re
    from scorestudio.engine import notation as N
    for land in (False, True):
        pg = N.render_print_pages(demo_song(), None, "normal", land)
        w, h = map(float, re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', pg[0]).groups())
        assert abs(w / h - (297 / 210 if land else 210 / 297)) < 0.01


# ---------------- 写真の向き ----------------
@pytest.fixture(scope="module")
def score_png(app, tmp_path_factory):
    from scorestudio.engine import omr
    s = Song()
    t = Track(name="p", program=0)
    t.notes = [Note(i, 1, p) for i, p in enumerate([60, 62, 64, 65, 67, 69, 71, 72] * 2)]
    s.tracks = [t]
    return omr.render_score_png(s, str(tmp_path_factory.mktemp("r") / "s.png"))


@pytest.mark.parametrize("ang", [0, 8, -14, 90, 180, 270, 193])
def test_orientation(score_png, ang):
    import cv2
    from scorestudio.engine import orient as O
    img = cv2.imread(score_png)
    k = (ang // 90) % 4
    rot = np.ascontiguousarray(np.rot90(img, k))
    rot = O._rotate(rot, ang - k * 90)
    out, a = O.straighten(rot)
    total = (a + ang) % 360
    assert min(total, 360 - total) < 1.0


def test_scanner_reports_unavailable_off_windows():
    from scorestudio.engine import scanner
    if os.name != "nt":
        assert scanner.available() is False
        with pytest.raises(RuntimeError):
            scanner.scan_page("x.png")


# ---------------- 6 パート分離・楽器の聞き分け ----------------
onnx = pytest.importorskip("onnx")


def _mock6(path):
    from onnx import helper, TensorProto as TP, numpy_helper
    from scorestudio.engine import separate as S
    w = numpy_helper.from_array(np.full((1, 6, 1, 1), 1 / 6, np.float32), "w")
    ax = numpy_helper.from_array(np.array([1], np.int64), "ax")
    g = helper.make_graph(
        [helper.make_node("Unsqueeze", ["mix", "ax"], ["u"]), helper.make_node("Mul", ["u", "w"], ["stems"])],
        "m", [helper.make_tensor_value_info("mix", TP.FLOAT, [1, 2, S.SEG])],
        [helper.make_tensor_value_info("stems", TP.FLOAT, [1, 6, 2, S.SEG])], [w, ax])
    m = helper.make_model(g, opset_imports=[helper.make_opsetid("", 17)])
    m.ir_version = 8
    onnx.save(m, str(path))


@pytest.mark.skipif(not SF, reason="音源なし")
def test_six_stems_and_instrument_guess(tmp_path):
    import soundfile as sf
    from scorestudio.engine import separate as S
    from scorestudio.engine.render import render_song
    mp = tmp_path / "m6.onnx"
    _mock6(mp)
    s = Song(tempo=100)
    t = Track(program=73, reverb=0.0)
    t.notes = [Note(i, 0.95, p) for i, p in enumerate([72, 74, 76, 77, 79, 77, 76, 74, 72, 76, 79, 84])]
    s.tracks = [t]
    buf = render_song(s, SF, 44100)
    wav = tmp_path / "flute.wav"
    sf.write(wav, buf, 44100)
    sess = S._session(str(mp))
    tracks, bpm = S.run(str(wav), ["other", "guitar"], 100, 0.5, session=sess, sf2=SF)
    other = next(t for t in tracks if t.name.startswith("その他"))
    assert other.program // 8 == 73 // 8                      # 笛の系統として聞き分ける
    assert "（" in other.name


@pytest.mark.skipif(not SF, reason="音源なし")
@pytest.mark.parametrize("stem,prog", [("guitar", 30), ("guitar", 25), ("bass", 34), ("other", 48), ("other", 73),
                                       ("other", 61), ("piano", 4), ("piano", 0)])
def test_match_instrument(stem, prog):
    from scorestudio.engine import separate as S, transcribe as T
    from scorestudio.engine.render import render_song
    s = Song(tempo=100)
    t = Track(program=prog, reverb=0.0)
    off = -24 if stem == "bass" else 0
    t.notes = [Note(i, 0.95, p + off) for i, p in enumerate([60, 62, 64, 65, 67, 65, 64, 62, 60, 64, 67, 72])]
    s.tracks = [t]
    x = render_song(s, SF, 44100).mean(axis=1)
    x = T.resample(x.astype(np.float32), 44100)
    x /= np.abs(x).max()
    raw = T.mono_notes(x, fmin=35, fmax=400) if stem == "bass" else T.poly_notes(x)
    g = S.match_instrument(stem, x, raw, SF)
    assert g // 8 == prog // 8, f"{g} は {prog} と別の系統"        # 同じ系統（例: 歪み系ギター、弦楽合奏）なら合格
