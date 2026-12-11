"""ヘッドレス GUI 操作テスト（pytest）。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from scorestudio.config import Settings
from scorestudio.engine.model import Song, Track
from scorestudio.gui.mainwindow import MainWindow
from scorestudio.gui.pianoroll import KEY_W, RULER_H


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(app):
    s = Song(title="t")
    s.tracks.append(Track(name="ピアノ"))
    w = MainWindow(Settings(), s)
    w.resize(1300, 800)
    w.show()
    QTest.qWait(50)
    yield w
    w.dirty = False
    w.close()


def pt(roll, beat, pitch):
    return QPoint(int(roll.beat_to_x(beat) + 3), int(roll.pitch_to_y(pitch) + roll.key_h / 2))


def test_add_move_resize_delete_undo(win):
    r = win.roll
    r.center_on_pitch(60)
    QTest.mouseClick(r, Qt.LeftButton, pos=pt(r, 1, 60))
    t = win.song.tracks[0]
    assert len(t.notes) == 1 and t.notes[0].pitch == 60 and t.notes[0].start == 1.0
    assert t.notes[0].length == 1.0
    # 移動（2拍右、2半音上）
    a = pt(r, 1.2, 60)
    QTest.mousePress(r, Qt.LeftButton, pos=a)
    QTest.mouseMove(r, a + QPoint(int(r.ppb * 2), -r.key_h * 2))
    QTest.mouseRelease(r, Qt.LeftButton, pos=a + QPoint(int(r.ppb * 2), -r.key_h * 2))
    assert t.notes[0].start == 3.0 and t.notes[0].pitch == 62
    # 長さ変更（右端をドラッグ）
    n = t.notes[0]
    edge = QPoint(int(r.beat_to_x(n.end) - 3), int(r.pitch_to_y(62) + 8))
    QTest.mousePress(r, Qt.LeftButton, pos=edge)
    QTest.mouseMove(r, edge + QPoint(int(r.ppb), 0))
    QTest.mouseRelease(r, Qt.LeftButton, pos=edge + QPoint(int(r.ppb), 0))
    assert t.notes[0].length == 2.0
    # 右クリック削除
    QTest.mouseClick(r, Qt.RightButton, pos=pt(r, 3.2, 62))
    assert len(win.song.tracks[0].notes) == 0
    # 元に戻す ×2
    win.undo.undo()
    assert len(win.song.tracks[0].notes) == 1 and win.song.tracks[0].notes[0].length == 2.0
    win.undo.undo()
    assert win.song.tracks[0].notes[0].length == 1.0
    win.undo.redo()
    assert win.song.tracks[0].notes[0].length == 2.0


def test_step_input_and_chord(win):
    win.step_b.setChecked(True)
    win.roll.cursor = 0
    win.set_note_len(0.5)
    k = win.kbd
    for p in (60, 62, 64):
        k.press(p); k.release(p)
    # 和音
    k.press(65); k.press(69); k.release(65); k.release(69)
    notes = win.song.tracks[0].notes
    assert [n.start for n in notes] == [0, 0.5, 1.0, 1.5, 1.5]
    assert win.roll.cursor == 2.0
    win.undo.undo()  # 和音の入力を取り消し
    assert len(win.song.tracks[0].notes) == 3


def test_pc_keyboard(win):
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtCore import QEvent
    win.step_b.setChecked(True)
    win.roll.cursor = 0
    for key in (Qt.Key_A, Qt.Key_D):
        win.keyPressEvent(QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier))
        win.keyReleaseEvent(QKeyEvent(QEvent.KeyRelease, key, Qt.NoModifier))
    ps = [n.pitch for n in win.song.tracks[0].notes]
    assert len(ps) == 2 and ps[1] - ps[0] == 4


def test_tempo_timesig_and_tracks(win):
    win.tempo.setValue(90); win._tempo()
    assert win.song.tempo == 90
    win.ts.setCurrentText("3/4")
    assert win.song.beats_per_bar == 3 and win.song.bar_length == 3.0
    win.song.tracks.append(Track(name="ベース", program=33))
    win.commit("x")
    win.tracks.set_song(win.song, 1)
    win.tracks.rows[1].pan.setValue(-60)
    assert win.song.tracks[1].pan == -0.6
    win.tracks.rows[1].solo.setChecked(True)
    assert win.song.audible_tracks() == [win.song.tracks[1]]
    win.undo.undo()
    assert not win.song.tracks[1].solo


def test_ruler_seek(win):
    r = win.roll
    QTest.mouseClick(r, Qt.LeftButton, pos=QPoint(int(r.beat_to_x(4)), RULER_H // 2))
    assert r.playhead == 4.0
