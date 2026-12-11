from .conftest import pump
from fractions import Fraction

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from scorestudio.engine import notation as N, scorelayout as L, scoreedit as E
from scorestudio.engine.model import Note, Song, Track, demo_song


# ---------- 記譜（画面なし） ----------
def test_triplets_voices_and_ids():
    s = Song()
    t = Track(name="m", program=73)
    for i, p in enumerate((72, 74, 76)):
        t.notes.append(Note(i / 3, 1 / 3, p))
    t.notes.append(Note(1, 1, 67, spell=-1))
    t.notes.append(Note(0, 4, 55, voice=2))
    s.tracks = [t]
    sc, idmap, staffs = N.build_score(s)
    assert staffs == [(0, 1, "treble")]
    xml = N.musicxml_string(s, sc)
    assert "<time-modification>" in xml          # 3連符
    notes = [v for v in idmap.values() if v["kind"] == "note"]
    assert {n["pitch"] for n in notes if n["voice"] == 1} == {72, 74, 76, 67}
    assert any(n["voice"] == 2 and n["pitch"] == 55 for n in notes)
    assert all(v["notes"] for v in notes)        # すべて曲の音符に結び付く


def test_grand_staff_split_and_drum_ids():
    s = demo_song()
    sc, idmap, staffs = N.build_score(s)
    assert (1, 1, "treble") in staffs and (1, 2, "bass") in staffs     # ピアノは大譜表
    assert (4, 1, "perc") in staffs
    drums = [v for v in idmap.values() if v["track"] == 4 and v["kind"] == "note"]
    assert drums and all(v["notes"] for v in drums)


def test_spelling_preference():
    from scorestudio.engine.notation import _spell
    assert _spell(61, 0, 1).nameWithOctave == "C#4"
    assert _spell(61, 0, -1).nameWithOctave == "D-4"


# ---------- 編集の部品 ----------
def test_edit_ops():
    s = Song()
    s.tracks = [Track(name="a", program=73)]
    k = E.add_note(s, 0, 1, 0.0, 60, 1.0)
    assert k and E.add_note(s, 0, 1, 0.0, 60, 1.0) is None            # 同じ音は二重に置かない
    ks = E.shift_pitch(s, [k], 1)
    assert s.tracks[0].notes[0].pitch == 61
    ks = E.accidental(s, ks, "natural")
    assert s.tracks[0].notes[0].pitch == 60
    ks = E.set_length(s, ks, E.length_value("e", dot=True))
    assert s.tracks[0].notes[0].length == 0.75
    ks = E.move(s, ks, 2.0, 4)
    n = s.tracks[0].notes[0]
    assert (n.start, n.pitch) == (2.0, 64)
    clip = E.copy(s, ks)
    new = E.paste(s, clip, 8.0)
    assert len(s.tracks[0].notes) == 2 and new[0][1] == 8.0
    assert E.make_rest(s, 0, 1, 8.0, 1.0) == 1
    assert E.delete(s, ks) == 1 and not s.tracks[0].notes


def test_length_values():
    assert E.length_value("q", triplet=True) == pytest.approx(2 / 3)
    assert E.length_value("e", dot=True) == 0.75


# ---------- 画面 ----------
@pytest.fixture(scope="module")
def win(qapp_module):
    from scorestudio.config import Settings
    from scorestudio.gui.mainwindow import MainWindow
    w = MainWindow(Settings(), demo_song())
    w.resize(1400, 900)
    w.show()
    w.tabs.setCurrentWidget(w.score)
    yield w
    w.dirty = False
    w.close()


@pytest.fixture(scope="module")
def qapp_module():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def wait_render(w, ms=90000):
    ed = w.score
    t = 0
    while (ed._stale or ed._render is not None or not ed.canvas.pages) and t < ms:
        pump(100)
        t += 100
    assert ed.canvas.pages and not ed._stale, "楽譜が作られませんでした"
    return ed


def click(ed, page, x, y, mods=Qt.NoModifier):
    ed._press_at(page, x, y, mods)
    ed._release_at(page, x, y)


def box(ed, page, measure, staff):
    return page.lay.box_for(measure, staff)


def test_click_adds_note_and_undo(win):
    ed = wait_render(win)
    ed.set_mode("input")
    ed.set_base("q")
    p = ed.canvas.pages[0]
    b = box(ed, p, 4, 0)
    n0 = len(win.song.tracks[0].notes)
    click(ed, p, b.x0 + (b.x1 - b.x0) * 0.3, L.y_of_step(b, 2))         # ト音記号の「ソ」
    n = win.song.tracks[0].notes[-1]
    assert len(win.song.tracks[0].notes) == n0 + 1 and (n.pitch, n.start, n.length) == (67, 16.0, 1.0)
    wait_render(win)
    win.undo.undo()
    assert len(win.song.tracks[0].notes) == n0
    wait_render(win)


def test_select_keys_delete_and_accidental(win):
    ed = wait_render(win)
    p = ed.canvas.pages[0]
    # 1小節目の 1 つ目の音（メロディ）を選ぶ
    eid = next(k for k, v in ed.idmap.items() if v["track"] == 0 and v["kind"] == "note" and v["at"] == 0)
    e = p.lay.elems[eid]
    click(ed, p, e.x, e.y)
    assert ed.sel and all(k[0] == 0 for k in ed.sel)
    pitch0 = next(iter(ed.sel))[2]
    ed.apply("up")
    assert any(n.pitch == pitch0 + 1 for n in win.song.tracks[0].notes)
    ed.apply("down")
    ed.apply("delete")
    assert not any(n.start == 0 and n.pitch == pitch0 for n in win.song.tracks[0].notes)
    win.undo.undo()
    win.undo.undo()
    win.undo.undo()
    wait_render(win)


def test_drag_moves_note(win):
    ed = wait_render(win)
    p = ed.canvas.pages[0]
    ed.set_mode("select")
    eid = next(k for k, v in ed.idmap.items() if v["track"] == 0 and v["kind"] == "note" and v["at"] == 1)
    e = p.lay.elems[eid]
    b = p.lay.box_for(e.measure, e.staff)
    ed._press_at(p, e.x, e.y, Qt.NoModifier)
    ed._move_to(p, e.x, e.y - b.sp * 2)             # 十分に動かす
    ed._release_at(p, e.x, e.y - b.sp)              # 線の間隔1つぶん上へ
    assert any(n.start == 1.0 and n.pitch == 64 for n in win.song.tracks[0].notes)    # 線1本ぶん上 = 2つ上の音（ド→ミ）
    win.undo.undo()
    wait_render(win)


def test_rest_mode_and_playhead(win):
    ed = wait_render(win)
    p = ed.canvas.pages[0]
    ed.set_mode("rest")
    b = box(ed, p, 0, 0)
    x = ed.canvas.pages[0].lay.x_at(2.0, 0, ed.idmap, Fraction(4))[0]
    before = len(win.song.tracks[0].notes)
    click(ed, p, x, (b.top + b.bottom) / 2)
    assert len(win.song.tracks[0].notes) == before - 1
    ed = wait_render(win)
    ed.set_playhead(3.0)
    assert ed.canvas.playx is not None
    win.undo.undo()
    ed.set_mode("input")
    wait_render(win)


def test_clef_change(win):
    ed = wait_render(win)
    win.tracks.select(0)
    ed.clef_c.setCurrentIndex(ed.clef_c.findData("bass"))
    ed._clef_chosen(ed.clef_c.currentIndex())
    assert win.song.tracks[0].clef == "bass"
    wait_render(win)
    assert ed.staffs[0] == (0, 1, "bass")
    win.undo.undo()
    wait_render(win)
