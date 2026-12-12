"""楽器ごとの書き出し（WAV / MP3 / MIDI）。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
import soundfile as sf

from scorestudio.config import Settings
from scorestudio.engine import export as ex
from scorestudio.engine.model import demo_song
from scorestudio.gui.mainwindow import export_job
from scorestudio.gui.dialogs import ExportDialog

SF2 = Settings().resolve_soundfont()


def test_dialog_lists_per_instrument_formats():
    keys = [k for k, _ in ExportDialog.FORMATS]
    assert {"stems", "stems_mp3", "stems_mid"} <= set(keys)


def test_stems_midi_one_file_per_track(tmp_path):
    song = demo_song()
    files = export_job(song, None, "stems_mid", 48000, "24bit", str(tmp_path / "曲.mid"))
    assert len(files) == len([t for t in song.tracks if t.notes])
    for f, t in zip(files, [t for t in song.tracks if t.notes]):
        assert t.name in f
        back = ex.import_midi(f)
        assert len(back.tracks) == 1
        assert sum(len(x.notes) for x in back.tracks) == len(t.notes)


@pytest.mark.skipif(SF2 is None, reason="音源なし")
@pytest.mark.parametrize("kind,ext", [("stems", "wav"), ("stems_mp3", "mp3")])
def test_stems_audio_files(tmp_path, kind, ext):
    song = demo_song()
    song.tracks = song.tracks[:2]
    files = export_job(song, SF2, kind, 48000, "24bit", str(tmp_path / f"s.{ext}"))
    assert len(files) == 2 and all(f.endswith("." + ext) for f in files)
    for f in files:
        assert os.path.getsize(f) > 5000
        if ext == "wav":
            assert sf.info(f).samplerate == 48000
