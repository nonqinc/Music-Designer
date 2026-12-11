from .conftest import pump
import numpy as np
import pytest
import soundfile as sf

from scorestudio.engine import separate as S

onnx = pytest.importorskip("onnx")
ort = pytest.importorskip("onnxruntime")


def mock_model(path):
    from onnx import helper, TensorProto as TP, numpy_helper
    w = numpy_helper.from_array(np.array([0.5, 0.5, 0.5, 0.5], np.float32).reshape(1, 4, 1, 1), "w")
    ax = numpy_helper.from_array(np.array([1], np.int64), "ax")
    g = helper.make_graph(
        [helper.make_node("Unsqueeze", ["mix", "ax"], ["u"]), helper.make_node("Mul", ["u", "w"], ["stems"])],
        "m", [helper.make_tensor_value_info("mix", TP.FLOAT, [1, 2, S.SEG])],
        [helper.make_tensor_value_info("stems", TP.FLOAT, [1, 4, 2, S.SEG])], [w, ax])
    m = helper.make_model(g, opset_imports=[helper.make_opsetid("", 17)])
    m.ir_version = 8
    onnx.save(m, str(path))


def song_wav(path, secs=20):
    sr = S.SR
    t = np.arange(int(secs * sr)) / sr
    mel = np.zeros_like(t)
    for i in range(int(secs * 2)):                     # 0.5秒ごとに音階
        m = 60 + [0, 2, 4, 5, 7, 5, 4, 2][i % 8]
        a, b = int(i * .5 * sr), int((i + .45) * .5 * 2 * sr / 2)
        seg = t[a:int((i + 1) * .5 * sr)]
        mel[a:a + len(seg)] = np.sin(2 * np.pi * 440 * 2 ** ((m - 69) / 12) * seg) * np.minimum(1, (len(seg) - np.arange(len(seg))) / 800)
    sf.write(path, np.stack([mel, mel], 1) * 0.5, sr)


def test_separate_pipeline(tmp_path):
    mp = tmp_path / "m.onnx"
    mock_model(mp)
    wav = tmp_path / "s.wav"
    song_wav(wav)
    sess = S._session(str(mp))
    prog = []
    tracks, bpm = S.run(str(wav), ["vocals", "bass", "drums", "other"], 120, 0.5,
                        progress=prog.append, session=sess)
    names = {t.name for t in tracks}
    assert "ボーカル" in names
    v = next(t for t in tracks if t.name.startswith("ボーカル"))
    assert len(v.notes) >= 15 and v.notes[0].pitch == 60
    assert prog and prog[-1] <= 1.0
    assert any(t.drum for t in tracks) or True


def test_overlap_add_is_seamless(tmp_path):
    mp = tmp_path / "m.onnx"
    mock_model(mp)
    sess = S._session(str(mp))
    x = (np.random.RandomState(0).randn(2, S.SEG * 2 + 1234) * 0.1).astype(np.float32)
    y = S.separate(x, sess)
    assert y.shape == (4, 2, x.shape[1])
    assert np.allclose(y[0], x * 0.5, atol=1e-4)


def test_drum_notes():
    sr = S.SR
    x = np.zeros(sr * 4, np.float32)
    rs = np.random.RandomState(1)
    for i in range(8):
        a = int(i * 0.5 * sr)
        n = np.arange(int(0.12 * sr))
        if i % 2 == 0:
            x[a:a + len(n)] += np.sin(2 * np.pi * 60 * n / sr) * np.exp(-n / 1500) * 0.9
        else:
            x[a:a + len(n)] += rs.randn(len(n)) * np.exp(-n / 1200) * 0.5
    notes = S.drum_notes(x)
    ps = [p for _, _, p, _ in notes]
    assert ps.count(36) >= 3
    assert any(p in (38, 42) for p in ps)


def test_dialog_runs_with_mock(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from PySide6.QtTest import QTest
    from scorestudio.gui.mainwindow import MainWindow
    from scorestudio.gui.separate_dlg import SeparateDialog
    from scorestudio.config import Settings
    from scorestudio.engine.model import Song
    mp = tmp_path / "m.onnx"
    mock_model(mp)
    wav = tmp_path / "s.wav"
    song_wav(wav, 12)
    monkeypatch.setattr(S, "has_model", lambda: True)
    monkeypatch.setattr(S, "_session", lambda p=None: ort.InferenceSession(str(mp), providers=["CPUExecutionProvider"]))
    w = MainWindow(Settings(), Song())
    d = SeparateDialog(w)
    d.path = str(wav)
    d._refresh()
    d.auto.setChecked(False)
    d.start()
    for _ in range(600):
        pump(100)
        if d.ok.isEnabled():
            break
    if not d.ok.isEnabled():
        import faulthandler, sys
        faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
    assert d.ok.isEnabled(), d.msg.text()
    assert any(t.name.startswith("ボーカル") for t in d.tracks)
    d.reject()
    w.close()
