"""サウンドデバイス出力（曲の再生＋画面鍵盤のリアルタイム音）。"""
from __future__ import annotations

import os
import threading

os.environ.setdefault("SD_ENABLE_ASIO", "1")  # Windows で ASIO を有効化

import numpy as np

try:
    import sounddevice as sd
except Exception:  # pragma: no cover
    sd = None

from .fluid import Synth
from .model import Track
from .render import configure_channel

LIVE_CH = 0


def available() -> bool:
    return sd is not None


def list_output_devices() -> list[dict]:
    """[{index, name, api, channels, default_sr}]（出力可能なもののみ）"""
    if sd is None:
        return []
    res = []
    try:
        apis = sd.query_hostapis()
        for i, d in enumerate(sd.query_devices()):
            if d["max_output_channels"] >= 2:
                res.append({"index": i, "name": d["name"], "api": apis[d["hostapi"]]["name"],
                            "channels": d["max_output_channels"],
                            "default_sr": int(d["default_samplerate"])})
    except Exception:
        pass
    order = {"ASIO": 0, "Windows WASAPI": 1, "Windows DirectSound": 2, "MME": 3}
    res.sort(key=lambda x: (order.get(x["api"], 5), x["name"]))
    return res


def default_output_index() -> int | None:
    if sd is None:
        return None
    try:
        return sd.default.device[1]
    except Exception:
        return None


def check_rate(device: int | None, sr: int) -> bool:
    if sd is None:
        return False
    try:
        sd.check_output_settings(device=device, samplerate=sr, channels=2, dtype="float32")
        return True
    except Exception:
        return False


class AudioEngine:
    """1 本の出力ストリームで「曲バッファ」と「鍵盤のライブ音」をミックスする。"""

    def __init__(self, sf2: str, sr: int = 48000, device: int | None = None,
                 blocksize: int = 512, exclusive: bool = False):
        self.sf2 = sf2
        self.sr = sr
        self.device = device
        self.blocksize = blocksize
        self.exclusive = exclusive
        self.stream = None
        self.live: Synth | None = None
        self._lock = threading.Lock()
        self._buf: np.ndarray | None = None
        self._pos = 0
        self.playing = False
        self.master = 1.0
        self.on_finished = None
        self.error: str | None = None

    # ---- ストリーム管理 ----
    def start(self):
        self.stop_stream()
        self.live_sr = self.sr if self.sr <= 96000 else self.sr // 2
        self.live = Synth(self.sf2, self.live_sr, channels=16, reverb=True)
        self._live_prev = np.zeros(2, np.float32)
        if sd is None:
            self.error = "サウンド出力ライブラリがありません"
            return
        extra = None
        try:
            api = sd.query_hostapis(sd.query_devices(self.device)["hostapi"])["name"] \
                if self.device is not None else ""
            if self.exclusive and "WASAPI" in api:
                extra = sd.WasapiSettings(exclusive=True)
        except Exception:
            pass
        try:
            self.stream = sd.OutputStream(samplerate=self.sr, channels=2, dtype="float32",
                                          device=self.device, blocksize=self.blocksize,
                                          latency="low", callback=self._cb, extra_settings=extra)
            self.stream.start()
            self.error = None
        except Exception as e:
            self.stream = None
            self.error = str(e)

    def _live_block(self, frames: int) -> np.ndarray:
        if self.live is None:
            return np.zeros((frames, 2), np.float32)
        if self.live_sr == self.sr:
            return self.live.render(frames)
        # 2 倍アップサンプリング（線形補間、ブロック境界も連続）
        half = (frames + 1) // 2
        h = self.live.render(half)
        src = np.vstack([self._live_prev[None, :], h])
        self._live_prev = h[-1].copy()
        x = np.arange(frames, dtype=np.float32) / 2.0 + 0.5
        xp = np.arange(half + 1, dtype=np.float32)
        out = np.empty((frames, 2), np.float32)
        out[:, 0] = np.interp(x, xp, src[:, 0])
        out[:, 1] = np.interp(x, xp, src[:, 1])
        return out

    def stop_stream(self):
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None
        if self.live is not None:
            self.live.close()
            self.live = None

    def _cb(self, outdata, frames, time_info, status):
        out = self._live_block(frames)
        finished = False
        with self._lock:
            if self.playing and self._buf is not None:
                end = min(self._pos + frames, len(self._buf))
                n = end - self._pos
                if n > 0:
                    out[:n] += self._buf[self._pos:end]
                self._pos = end
                if self._pos >= len(self._buf):
                    self.playing = False
                    finished = True
        out *= self.master
        np.clip(out, -1.0, 1.0, out=out)
        outdata[:] = out
        if finished and self.on_finished:
            try:
                self.on_finished()
            except Exception:
                pass

    # ---- 曲の再生 ----
    def play(self, buf: np.ndarray, start_frame: int = 0):
        with self._lock:
            self._buf = buf
            self._pos = max(0, min(start_frame, len(buf)))
            self.playing = True

    def stop(self):
        with self._lock:
            self.playing = False

    @property
    def position_frames(self) -> int:
        return self._pos

    # ---- ライブ音（鍵盤） ----
    def set_live_track(self, t: Track):
        if self.live is not None:
            configure_channel(self.live, LIVE_CH, t)

    def note_on(self, pitch: int, vel: int = 100):
        if self.live is not None:
            self.live.noteon(LIVE_CH, pitch, vel)

    def note_off(self, pitch: int):
        if self.live is not None:
            self.live.noteoff(LIVE_CH, pitch)
