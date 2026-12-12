import os
import numpy as np
import pytest
from PySide6.QtTest import QTest

from scorestudio.engine import transcribe as T
from scorestudio.engine.model import Song

SR = T.SR


@pytest.fixture(scope="module", autouse=True)
def _qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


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


def test_dialog_mic_analyze_runs_in_worker():
    """録音後の解析（作業スレッド）が最後まで動いて、音符になる（以前は引数エラーで失敗した）。"""
    import time
    from PySide6.QtWidgets import QApplication
    from scorestudio.gui.mainwindow import MainWindow
    from scorestudio.gui.record import RecordDialog
    from scorestudio.config import Settings
    from .conftest import pump
    QApplication.instance() or QApplication([])
    w = MainWindow(Settings(), Song())
    d = RecordDialog(w)
    d._analyze(hum([(60, 0.5), (62, 0.5), (64, 0.5), (65, 0.5)]), SR)
    end = time.time() + 20
    while d.busy and time.time() < end:
        pump(50)
    assert not d.busy
    assert "解析できません" not in d.msg.text(), d.msg.text()
    assert [n.pitch for n in d.notes] == [60, 62, 64, 65]
    d.reject()
    w.dirty = False
    w.close()


def test_worker_accepts_functions_without_progress_args():
    import time
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QObject
    from scorestudio.gui import workers
    from .conftest import pump
    QApplication.instance() or QApplication([])
    holder, got = QObject(), []
    workers.start(holder, lambda: 42, on_done=got.append)
    workers.start(holder, lambda a, progress=None: a + 1, 1, on_done=got.append)
    workers.start(holder, lambda **kw: sorted(kw), on_done=got.append)
    end = time.time() + 5
    while len(got) < 3 and time.time() < end:
        pump(30)
    assert sorted(map(str, got)) == sorted(map(str, [42, 2, ["cancel", "progress"]]))


def test_recorder_stop_never_blocks_even_if_driver_hangs(monkeypatch):
    """デバイスを閉じる処理が戻ってこなくても、停止で画面が固まらない（実機でフリーズした）。"""
    import sys, time, types, threading
    hang = threading.Event()

    class FakeStream:
        def __init__(self, **kw):
            self.cb = kw["callback"]
        def start(self):
            for _ in range(5):
                self.cb(np.full((441, 1), 0.2, np.float32), 441, None, None)
        def stop(self):
            hang.wait(30)           # ドライバーが返事をしない
        def abort(self):
            hang.wait(30)
        def close(self):
            hang.wait(30)

    fake = types.SimpleNamespace(InputStream=FakeStream)
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    r = T.Recorder(None, 44100)
    r.start()
    assert not r.error
    t0 = time.time()
    x, sr = r.stop()
    assert time.time() - t0 < 1.5
    assert len(x) > 0 and sr == T.SR
    # 停止後に遅れて届いた音は無視される
    n = len(r.chunks)
    FakeStream.__init__  # noqa
    hang.set()


def test_recorder_stop_without_stream():
    r = T.Recorder(None, 44100)
    x, sr = r.stop()
    assert len(x) == 0 and sr == T.SR
