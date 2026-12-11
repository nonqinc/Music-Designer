import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import numpy as np
from scorestudio.config import Settings
from scorestudio.engine.audio import AudioEngine
from scorestudio.engine.fluid import Synth
from scorestudio.engine.model import demo_song, Track
from scorestudio.engine.render import render_song

SF = Settings().resolve_soundfont()


def _engine(sr):
    e = AudioEngine(SF, sr)
    e.live_sr = sr if sr <= 96000 else sr // 2
    e.live = Synth(SF, e.live_sr, channels=16)
    e._live_prev = np.zeros(2, np.float32)
    return e


def test_callback_mix_and_finish():
    e = _engine(48000)
    buf = render_song(demo_song(), SF, 48000)
    done = []
    e.on_finished = lambda: done.append(1)
    e.play(buf, 0)
    out = np.zeros((512, 2), np.float32)
    total = 0
    while e.playing:
        e._cb(out, 512, None, None)
        total += 512
    assert done and total >= len(buf)


def test_live_note_192k():
    e = _engine(192000)
    e.set_live_track(Track(program=0))
    e.note_on(69, 110)
    out = np.zeros((1024, 2), np.float32)
    blocks = []
    for _ in range(40):
        e._cb(out, 1024, None, None)
        blocks.append(out.copy())
    a = np.concatenate(blocks)[:, 0]
    assert np.abs(a).max() > 0.01
    # 基本周波数が 440Hz 付近か（ピッチずれ検出）
    seg = a[20000:20000 + 65536]
    spec = np.abs(np.fft.rfft(seg * np.hanning(len(seg))))
    f = np.fft.rfftfreq(len(seg), 1 / 192000)
    lo = (f > 100) & (f < 2000)
    peak = f[lo][np.argmax(spec[lo])]
    assert abs(peak - 440) < 15 or abs(peak - 880) < 30, peak
