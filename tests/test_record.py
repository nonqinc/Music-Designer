import numpy as np
from PySide6.QtTest import QTest

from scorestudio.engine import transcribe as T
from scorestudio.engine.model import Song

SR = T.SR


def tone(m, d):
    t = np.arange(int(d * SR)) / SR
    f = 440 * 2 ** ((m - 69) / 12) * (1 + 0.01 * np.sin(2 * np.pi * 5 * t))
    ph = 2 * np.pi * np.cumsum(f) / SR
    return ((np.sin(ph) + 0.4 * np.sin(2 * ph)) * np.minimum(1, np.minimum(t / 0.02, (d - t) / 0.03)))


def hum(mel):
    parts = [np.zeros(int(0.2 * SR))]
    for m, d in mel:
        parts += [tone(m, d * 0.93), np.zeros(int(d * 0.07 * SR))]
    return np.concatenate(parts).astype(np.float32)


def test_mono_pitches_and_order():
    mel = [(60, .5), (64, .5), (67, .5), (72, 1.0), (67, .5), (64, .5)]
    notes, bpm = T.analyze(hum(mel), SR, "mono", 120)
    assert bpm == 120
    assert [n.pitch for n in notes] == [m for m, _ in mel]
    assert all(b.start > a.start for a, b in zip(notes, notes[1:]))


def test_silence_gives_nothing():
    notes, _ = T.analyze(np.zeros(SR * 2, np.float32), SR, "mono", 120)
    assert notes == []


def test_poly_chord():
    x = sum(tone(m, 2.0) for m in (60, 64, 67)).astype(np.float32)
    notes, _ = T.analyze(x, SR, "poly", 120)
    assert {60, 64, 67} <= {n.pitch for n in notes}


def test_dialog_midi_record(qtbot_app=None):
    from scorestudio.gui.mainwindow import MainWindow
    from scorestudio.gui.record import RecordDialog
    from scorestudio.config import Settings
    w = MainWindow(Settings(), Song())
    d = RecordDialog(w)
    d.src.setCurrentIndex(2)
    d.toggle()                    # 録音開始
    assert d.midi_on
    t0 = 100.0
    for i, p in enumerate((60, 62, 64)):
        w.midi.note.emit(True, p, 90, t0 + i * 0.5)
        w.midi.note.emit(False, p, 0, t0 + i * 0.5 + 0.4)
    QTest.qWait(30)
    d.toggle()                    # 停止
    assert [n.pitch for n in d.notes] == [60, 62, 64]
    assert [n.start for n in d.notes] == [0.0, 1.0, 2.0]    # 120BPM: 0.5秒=1拍
    assert d.ok.isEnabled()
    d.reject()
    w.close()
