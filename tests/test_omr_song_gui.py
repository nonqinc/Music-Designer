"""写真から読み取った曲（調号つき）を、画面にそのまま読み込んでも落ちない。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import time
import pytest
from PySide6.QtWidgets import QApplication

from scorestudio.config import Settings
from scorestudio.engine import omr
from scorestudio.engine.model import Song, fifths_of
from scorestudio.gui.mainwindow import MainWindow
from .conftest import pump


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _xml(tmp_path, fifths):
    from music21 import stream, note, key, meter, tempo
    sc = stream.Score()
    p = stream.Part()
    p.append(key.KeySignature(fifths))
    p.append(meter.TimeSignature("3/4"))
    p.append(tempo.MetronomeMark(number=90))
    for m in ("E-4", "G4", "B-4", "C5", "B-4", "G4"):
        p.append(note.Note(m, quarterLength=1))
    sc.insert(0, p)
    f = tmp_path / "s.musicxml"
    sc.write("musicxml", fp=str(f))
    return str(f)


@pytest.mark.parametrize("fifths", [-3, 0, 2])
def test_read_musicxml_key_is_int_and_gui_shows_it(app, tmp_path, monkeypatch, fifths):
    monkeypatch.setattr(Settings, "save", lambda self: None)
    song = omr.read_musicxml(_xml(tmp_path, fifths))
    assert isinstance(song.key, int) and song.key == fifths
    assert (song.beats_per_bar, song.beat_unit) == (3, 4)
    w = MainWindow(Settings(), Song())
    w.resize(1300, 800)
    w.show()
    w.load_song(song)
    pump(100)
    w.grab()                                   # ピアノロール・鍵盤の描画（以前は落ちた）
    w.tabs.setCurrentWidget(w.score)
    end = time.time() + 40
    while time.time() < end and not w.score.canvas.pages:
        pump(100)
    assert w.score.canvas.pages, getattr(w.score.canvas, "error", "")   # 五線譜が出る
    w.grab()
    w.dirty = False
    w.close()


def test_old_string_key_is_repaired():
    assert fifths_of("Bb") == -2 and fifths_of("Em") == 1 and fifths_of("F#m") == 3
    assert fifths_of(3) == 3 and fifths_of("2") == 2 and fifths_of("???") == 0 and fifths_of(None) == 0
    s = Song.from_dict({"key": "Eb", "tracks": []})
    assert s.key == -3
