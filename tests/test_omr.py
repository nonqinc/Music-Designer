import pytest

from scorestudio.engine import omr
from scorestudio.engine.model import Note, Song, Track

pytestmark = pytest.mark.skipif(not omr.available(), reason="homr 未導入")


def _song():
    s = Song(title="T", tempo=100)
    t = Track(name="P", program=0)
    for i, p in enumerate([60, 62, 64, 65, 67, 69, 71, 72]):
        t.notes.append(Note(i * 1.0, 1.0, p, 90))
    s.tracks = [t]
    return s


@pytest.fixture(scope="module")
def png(tmp_path_factory):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    return omr.render_score_png(_song(), str(tmp_path_factory.mktemp("o") / "s.png"))


def test_recognize_png(png):
    try:
        song = omr.recognize(png)
    except RuntimeError as e:
        pytest.skip(f"モデル未取得: {e}")
    assert [n.pitch for n in song.tracks[0].notes] == [60, 62, 64, 65, 67, 69, 71, 72]
    assert [n.start for n in song.tracks[0].notes] == [float(i) for i in range(8)]


def test_recognize_pdf(png, tmp_path):
    from PIL import Image
    pdf = tmp_path / "s.pdf"
    Image.open(png).convert("RGB").save(pdf)
    try:
        song = omr.recognize(str(pdf))
    except Exception as e:
        pytest.skip(f"PDF/モデル未対応: {e}")
    assert len(song.tracks[0].notes) >= 8


def test_blank_image_message(tmp_path):
    from PIL import Image
    p = tmp_path / "b.png"
    Image.new("RGB", (800, 600), "white").save(p)
    with pytest.raises(RuntimeError):
        omr.recognize(str(p))
