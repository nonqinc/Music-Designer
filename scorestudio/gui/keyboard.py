"""画面上の鍵盤（クリック／PCキーボードで演奏・入力）。"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal, QRectF
from PySide6.QtGui import QPainter, QColor, QFont, QPen
from PySide6.QtWidgets import QWidget

from ..engine.instruments import NOTE_NAMES_JA

WHITE = [0, 2, 4, 5, 7, 9, 11]
BLACK_POS = {1: 0, 3: 1, 6: 3, 8: 4, 10: 5}  # 黒鍵 → 左隣の白鍵インデックス

# PC キー → 半音（基準オクターブから）
PC_KEYS = {
    Qt.Key_A: 0, Qt.Key_W: 1, Qt.Key_S: 2, Qt.Key_E: 3, Qt.Key_D: 4, Qt.Key_F: 5,
    Qt.Key_T: 6, Qt.Key_G: 7, Qt.Key_Y: 8, Qt.Key_H: 9, Qt.Key_U: 10, Qt.Key_J: 11,
    Qt.Key_K: 12, Qt.Key_O: 13, Qt.Key_L: 14, Qt.Key_P: 15, Qt.Key_Semicolon: 16,
}


class Keyboard(QWidget):
    note_on = Signal(int)
    note_off = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.base_octave = 3          # 左端のオクターブ（C3）
        self.octaves = 3
        self.held: set[int] = set()
        self._mouse_note = None
        self.setMinimumHeight(90)
        self.setMaximumHeight(120)
        self.setFocusPolicy(Qt.NoFocus)

    @property
    def low(self) -> int:
        return 12 * (self.base_octave + 1)

    def set_octave(self, o: int):
        self.base_octave = max(0, min(7, o))
        self.update()

    def _layout(self):
        nw = 7 * self.octaves + 1
        ww = self.width() / nw
        keys = []  # (pitch, rect, black)
        for o in range(self.octaves + 1):
            for i, s in enumerate(WHITE):
                if o == self.octaves and i > 0:
                    break
                x = (o * 7 + i) * ww
                keys.append((self.low + o * 12 + s, QRectF(x, 0, ww, self.height()), False))
        for o in range(self.octaves):
            for s, wi in BLACK_POS.items():
                x = (o * 7 + wi + 1) * ww - ww * 0.3
                keys.append((self.low + o * 12 + s, QRectF(x, 0, ww * 0.6, self.height() * 0.6), True))
        return keys

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        keys = self._layout()
        f = QFont(self.font())
        f.setPointSizeF(8)
        p.setFont(f)
        for pitch, r, black in keys:
            if black:
                continue
            on = pitch in self.held
            p.setPen(QPen(QColor("#888"), 1))
            p.setBrush(QColor("#9CC1FF") if on else QColor("#FAFAF7"))
            p.drawRoundedRect(r.adjusted(0.5, 0, -0.5, -0.5), 3, 3)
            p.setPen(QColor("#555"))
            name = NOTE_NAMES_JA[pitch % 12]
            if pitch % 12 == 0:
                name += f"\n{pitch // 12 - 1}"
            p.drawText(r.adjusted(0, 0, 0, -4), Qt.AlignBottom | Qt.AlignHCenter, name)
        for pitch, r, black in keys:
            if not black:
                continue
            on = pitch in self.held
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#4F8CFF") if on else QColor("#1A1A1A"))
            p.drawRoundedRect(r, 2, 2)

    def pitch_at(self, pos):
        keys = self._layout()
        for pitch, r, black in keys:
            if black and r.contains(pos):
                return pitch
        for pitch, r, black in keys:
            if not black and r.contains(pos):
                return pitch
        return None

    def press(self, pitch):
        if pitch is None or pitch in self.held:
            return
        self.held.add(pitch)
        self.note_on.emit(pitch)
        self.update()

    def release(self, pitch):
        if pitch in self.held:
            self.held.discard(pitch)
            self.note_off.emit(pitch)
            self.update()

    def mousePressEvent(self, e):
        self._mouse_note = self.pitch_at(e.position())
        self.press(self._mouse_note)

    def mouseMoveEvent(self, e):
        if self._mouse_note is None:
            return
        p = self.pitch_at(e.position())
        if p != self._mouse_note and p is not None:
            self.release(self._mouse_note)
            self._mouse_note = p
            self.press(p)

    def mouseReleaseEvent(self, e):
        if self._mouse_note is not None:
            self.release(self._mouse_note)
            self._mouse_note = None

    # PC キーボード（メインウィンドウから呼ぶ）
    def pc_key(self, key, down: bool) -> bool:
        if key not in PC_KEYS:
            return False
        pitch = self.low + 12 + PC_KEYS[key] if self.octaves >= 2 else self.low + PC_KEYS[key]
        pitch = min(127, pitch)
        if down:
            self.press(pitch)
        else:
            self.release(pitch)
        return True
