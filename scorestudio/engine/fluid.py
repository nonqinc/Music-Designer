"""FluidSynth の最小 ctypes バインディング（float 出力・ハイレゾ対応）。"""
from __future__ import annotations

import ctypes
import ctypes.util
import os
import sys
from pathlib import Path

import numpy as np

_lib = None

CHANNEL_TYPE_MELODIC = 0
CHANNEL_TYPE_DRUM = 1
INTERP_HIGHEST = 7


def _candidate_dirs():
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    yield base / "fluidsynth" / "bin"
    yield base / "fluidsynth"
    yield base


def load_library():
    global _lib
    if _lib is not None:
        return _lib
    names = []
    if sys.platform == "win32":
        for d in _candidate_dirs():
            if d.is_dir():
                try:
                    os.add_dll_directory(str(d))
                except Exception:
                    pass
                os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
                for f in sorted(d.glob("libfluidsynth*.dll")):
                    names.append(str(f))
        names += ["libfluidsynth-3.dll", "libfluidsynth-2.dll", "fluidsynth.dll"]
    else:
        found = ctypes.util.find_library("fluidsynth")
        if found:
            names.append(found)
        names += ["libfluidsynth.so.3", "libfluidsynth.so.2", "libfluidsynth.dylib"]
    last = None
    for n in names:
        try:
            _lib = ctypes.CDLL(n)
            break
        except OSError as e:  # pragma: no cover
            last = e
    if _lib is None:
        raise RuntimeError(f"FluidSynth ライブラリが見つかりません: {last}")
    _setup(_lib)
    return _lib


def _setup(L):
    vp, ci, cd, cs = ctypes.c_void_p, ctypes.c_int, ctypes.c_double, ctypes.c_char_p
    sig = {
        "new_fluid_settings": (vp, []),
        "delete_fluid_settings": (None, [vp]),
        "fluid_settings_setnum": (ci, [vp, cs, cd]),
        "fluid_settings_setint": (ci, [vp, cs, ci]),
        "fluid_settings_setstr": (ci, [vp, cs, cs]),
        "new_fluid_synth": (vp, [vp]),
        "delete_fluid_synth": (None, [vp]),
        "fluid_synth_sfload": (ci, [vp, cs, ci]),
        "fluid_synth_program_select": (ci, [vp, ci, ci, ci, ci]),
        "fluid_synth_noteon": (ci, [vp, ci, ci, ci]),
        "fluid_synth_noteoff": (ci, [vp, ci, ci]),
        "fluid_synth_cc": (ci, [vp, ci, ci, ci]),
        "fluid_synth_all_notes_off": (ci, [vp, ci]),
        "fluid_synth_all_sounds_off": (ci, [vp, ci]),
        "fluid_synth_system_reset": (ci, [vp]),
        "fluid_synth_set_gain": (None, [vp, ctypes.c_float]),
        "fluid_synth_set_interp_method": (ci, [vp, ci, ci]),
        "fluid_synth_set_channel_type": (ci, [vp, ci, ci]),
        "fluid_synth_write_float": (ci, [vp, ci, vp, ci, ci, vp, ci, ci]),
        "fluid_synth_get_sfont_by_id": (vp, [vp, ci]),
        "fluid_sfont_get_preset": (vp, [vp, ci, ci]),
        "fluid_preset_get_name": (cs, [vp]),
    }
    for name, (res, args) in sig.items():
        try:
            f = getattr(L, name)
        except AttributeError:
            continue
        f.restype = res
        f.argtypes = args


class Synth:
    """1 インスタンス = 1 サンプルレート。チャンネル数は最大 256。"""

    def __init__(self, sf2_path: str, sample_rate: int = 48000, channels: int = 64,
                 reverb: bool = True, chorus: bool = False):
        L = load_library()
        self.L = L
        self.sample_rate = int(sample_rate)
        self.channels = int(channels)
        self.frames_written = 0
        self.settings = L.new_fluid_settings()
        L.fluid_settings_setnum(self.settings, b"synth.sample-rate", float(sample_rate))
        L.fluid_settings_setint(self.settings, b"synth.midi-channels", self.channels)
        L.fluid_settings_setint(self.settings, b"synth.polyphony", 1024)
        L.fluid_settings_setint(self.settings, b"synth.reverb.active", 1 if reverb else 0)
        L.fluid_settings_setint(self.settings, b"synth.chorus.active", 1 if chorus else 0)
        L.fluid_settings_setint(self.settings, b"synth.cpu-cores", max(1, (os.cpu_count() or 2) - 1))
        self.synth = L.new_fluid_synth(self.settings)
        if not self.synth:
            raise RuntimeError("シンセサイザーを初期化できません")
        L.fluid_synth_set_gain(self.synth, ctypes.c_float(0.5))
        self.sfid = L.fluid_synth_sfload(self.synth, str(sf2_path).encode("utf-8"), 1)
        if self.sfid < 0:
            # Windows の日本語パス対策（ANSI）
            try:
                self.sfid = L.fluid_synth_sfload(self.synth, str(sf2_path).encode("mbcs"), 1)
            except Exception:
                pass
        if self.sfid < 0:
            raise RuntimeError(f"音源(SoundFont)を読み込めません: {sf2_path}")
        try:
            L.fluid_synth_set_interp_method(self.synth, -1, INTERP_HIGHEST)
        except Exception:
            pass

    def setup_channel(self, ch: int, program: int, drum: bool):
        L = self.L
        if hasattr(L, "fluid_synth_set_channel_type"):
            L.fluid_synth_set_channel_type(self.synth, ch,
                                           CHANNEL_TYPE_DRUM if drum else CHANNEL_TYPE_MELODIC)
        bank = 128 if drum else 0
        r = L.fluid_synth_program_select(self.synth, ch, self.sfid, bank, int(program))
        if r != 0 and drum:
            L.fluid_synth_program_select(self.synth, ch, self.sfid, 128, 0)
        elif r != 0:
            L.fluid_synth_program_select(self.synth, ch, self.sfid, 0, 0)

    def cc(self, ch, num, val):
        self.L.fluid_synth_cc(self.synth, ch, int(num), int(max(0, min(127, val))))

    def noteon(self, ch, key, vel):
        self.L.fluid_synth_noteon(self.synth, ch, int(key), int(max(1, min(127, vel))))

    def noteoff(self, ch, key):
        self.L.fluid_synth_noteoff(self.synth, ch, int(key))

    def all_off(self):
        for ch in range(self.channels):
            self.L.fluid_synth_all_sounds_off(self.synth, ch)

    BLOCK = 64   # FluidSynth の内部処理単位

    def reset(self):
        """初期状態に戻し、内部ブロックの位置も揃える（毎回同じ音が出るように）。"""
        self.L.fluid_synth_system_reset(self.synth)
        pad = (-self.frames_written) % self.BLOCK
        if pad:
            self.render(pad)

    def preset_name(self, bank: int, program: int) -> str | None:
        try:
            sf = self.L.fluid_synth_get_sfont_by_id(self.synth, self.sfid)
            p = self.L.fluid_sfont_get_preset(sf, bank, program)
            if p:
                n = self.L.fluid_preset_get_name(p)
                return n.decode("latin-1") if n else None
        except Exception:
            return None
        return None

    def render(self, frames: int) -> np.ndarray:
        """frames 分のステレオ float32 (frames, 2) を返す。"""
        out = np.zeros((frames, 2), dtype=np.float32)
        if frames <= 0:
            return out
        self.frames_written += frames
        ptr = out.ctypes.data
        self.L.fluid_synth_write_float(self.synth, frames, ptr, 0, 2, ptr, 1, 2)
        return out

    def close(self):
        if getattr(self, "synth", None):
            self.L.delete_fluid_synth(self.synth)
            self.synth = None
        if getattr(self, "settings", None):
            self.L.delete_fluid_settings(self.settings)
            self.settings = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass
