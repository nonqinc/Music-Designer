"""MIDI キーボード入力（mido + python-rtmidi。無い環境では自動的に無効）。"""
from __future__ import annotations

import time

from PySide6.QtCore import QObject, Signal


def available() -> bool:
    try:
        import mido
        mido.get_input_names()
        return True
    except Exception:
        return False


def list_inputs() -> list[str]:
    try:
        import mido
        return list(mido.get_input_names())
    except Exception:
        return []


class MidiIn(QObject):
    """note(on:bool, pitch, velocity, 時刻[秒]) を GUI スレッドへ届ける。"""
    note = Signal(bool, int, int, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.port = None
        self.name = ""

    def open(self, name: str) -> str:
        self.close()
        try:
            import mido
            self.port = mido.open_input(name, callback=self._cb)
            self.name = name
            return ""
        except Exception as e:
            self.port = None
            return str(e)

    def _cb(self, msg):
        if msg.type == "note_on" and msg.velocity > 0:
            self.note.emit(True, msg.note, msg.velocity, time.monotonic())
        elif msg.type in ("note_off", "note_on"):
            self.note.emit(False, msg.note, 0, time.monotonic())

    def close(self):
        if self.port is not None:
            try:
                self.port.close()
            except Exception:
                pass
        self.port = None
        self.name = ""
