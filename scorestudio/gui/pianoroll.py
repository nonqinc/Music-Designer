"""ピアノロール（マウスで音符を置くかんたん入力）。"""
from __future__ import annotations

import math

from PySide6.QtCore import Qt, Signal, QRectF, QPointF
from PySide6.QtGui import QPainter, QColor, QPen, QFont, QFontMetrics
from PySide6.QtWidgets import QWidget, QScrollBar, QGridLayout

from ..engine.model import Song, Note
from ..engine.instruments import DRUM_NOTES, note_label
from .theme import track_color

KEY_W = 74
RULER_H = 26
EDGE = 7


def is_black(p: int) -> bool:
    return p % 12 in (1, 3, 6, 8, 10)


class PianoRoll(QWidget):
    changed = Signal(str)            # 編集確定（undo 用の説明）
    seek = Signal(float)             # ルーラークリック → 再生位置（拍）
    preview_on = Signal(int)
    preview_off = Signal(int)
    view_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.song: Song | None = None
        self.track = 0
        self.ppb = 56.0           # 1 拍あたりのピクセル
        self.key_h = 16
        self.sx = 0.0             # 横スクロール（px）
        self.sy = 0.0             # 縦スクロール（px）
        self.note_len = 1.0       # 新しい音符の長さ（拍）
        self.playhead = 0.0
        self.cursor = 0.0         # ステップ入力カーソル
        self.show_cursor = False
        self.selected: set[int] = set()  # id(Note)
        self._drag = None
        self._preview = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumHeight(200)

    # ---- 基本 ----
    def set_song(self, song: Song):
        self.song = song
        self.selected.clear()
        self.update()

    def set_track(self, i: int):
        self.track = i
        self.selected.clear()
        self.update()

    def cur_track(self):
        if self.song and 0 <= self.track < len(self.song.tracks):
            return self.song.tracks[self.track]
        return None

    @property
    def snap(self) -> float:
        return max(0.25, min(self.note_len, 1.0))

    def total_beats(self) -> float:
        if not self.song:
            return 32
        return self.song.length_bars(16) * self.song.bar_length

    def content_w(self):
        return self.total_beats() * self.ppb

    def content_h(self):
        return 128 * self.key_h

    def grid_w(self):
        return max(1, self.width() - KEY_W)

    def grid_h(self):
        return max(1, self.height() - RULER_H)

    # 座標変換
    def beat_to_x(self, b):
        return KEY_W + b * self.ppb - self.sx

    def x_to_beat(self, x):
        return (x - KEY_W + self.sx) / self.ppb

    def pitch_to_y(self, p):
        return RULER_H + (127 - p) * self.key_h - self.sy

    def y_to_pitch(self, y):
        return int(127 - math.floor((y - RULER_H + self.sy) / self.key_h))

    def center_on_pitch(self, p: int):
        self.sy = max(0, (127 - p) * self.key_h - self.grid_h() / 2)
        self.clamp()

    def ensure_beat_visible(self, b: float):
        x = b * self.ppb
        if x < self.sx or x > self.sx + self.grid_w() - 40:
            self.sx = max(0.0, x - self.grid_w() * 0.15)
            self.clamp()
            self.view_changed.emit()

    def clamp(self):
        self.sx = max(0.0, min(self.sx, max(0.0, self.content_w() - self.grid_w() + 200)))
        self.sy = max(0.0, min(self.sy, max(0.0, self.content_h() - self.grid_h())))

    def zoom(self, f: float, anchor_x: float | None = None):
        anchor_x = anchor_x if anchor_x is not None else KEY_W + self.grid_w() / 2
        b = self.x_to_beat(anchor_x)
        self.ppb = max(12.0, min(400.0, self.ppb * f))
        self.sx = b * self.ppb - (anchor_x - KEY_W)
        self.clamp()
        self.view_changed.emit()
        self.update()

    # ---- 描画 ----
    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor("#1A1D23"))
        if not self.song:
            return
        song = self.song
        tr = self.cur_track()
        drum = bool(tr and tr.drum)
        lo = max(0, self.y_to_pitch(h) - 1)
        hi = min(127, self.y_to_pitch(RULER_H) + 1)
        # 行
        for pi in range(lo, hi + 1):
            y = self.pitch_to_y(pi)
            c = QColor("#1F232A") if (is_black(pi) and not drum) else QColor("#262A32")
            if drum and pi in DRUM_NOTES:
                c = QColor("#2A2F38")
            p.fillRect(QRectF(KEY_W, y, w - KEY_W, self.key_h), c)
            if pi % 12 == 0 and not drum:
                p.setPen(QColor("#3A404C"))
                p.drawLine(KEY_W, int(y + self.key_h), w, int(y + self.key_h))
        # 縦線
        b0 = max(0, int(self.x_to_beat(KEY_W)))
        b1 = int(self.x_to_beat(w)) + 1
        bl = song.bar_length
        sub = self.snap if self.ppb * self.snap >= 10 else 1.0
        n = int(b0 / sub)
        while n * sub <= b1:
            b = n * sub
            x = self.beat_to_x(b)
            if abs(b / bl - round(b / bl)) < 1e-6:
                p.setPen(QPen(QColor("#5A6170"), 1))
            elif abs(b - round(b)) < 1e-6:
                p.setPen(QPen(QColor("#363B46"), 1))
            else:
                p.setPen(QPen(QColor("#2C3039"), 1, Qt.DotLine))
            p.drawLine(int(x), RULER_H, int(x), h)
            n += 1
        # 他トラックのゴースト
        for ti, t in enumerate(song.tracks):
            if ti == self.track or t.drum != drum:
                continue
            col = QColor(track_color(ti))
            col.setAlpha(55)
            for nt in t.notes:
                if nt.end < b0 or nt.start > b1 or not (lo <= nt.pitch <= hi):
                    continue
                r = self._note_rect(nt)
                p.fillRect(r, col)
        # 現在トラック
        if tr:
            col = track_color(self.track)
            font = QFont(self.font())
            font.setPointSizeF(7.5)
            p.setFont(font)
            p.setRenderHint(QPainter.Antialiasing, True)
            for nt in tr.notes:
                if nt.end < b0 or nt.start > b1 or not (lo <= nt.pitch <= hi):
                    continue
                r = self._note_rect(nt)
                sel = id(nt) in self.selected
                c = QColor("#FFFFFF") if sel else QColor(col)
                c2 = QColor(c)
                c2.setAlpha(int(110 + nt.velocity))
                p.setPen(QPen(c.darker(150), 1))
                p.setBrush(c2)
                p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 3, 3)
                if r.width() > 26 and self.key_h >= 12:
                    p.setPen(QColor("#10131A"))
                    lab = DRUM_NOTES.get(nt.pitch, note_label(nt.pitch)) if drum else note_label(nt.pitch)
                    if nt.lyric:
                        lab = nt.lyric
                    p.drawText(r.adjusted(4, 0, -2, 0), Qt.AlignVCenter | Qt.AlignLeft, lab)
            p.setRenderHint(QPainter.Antialiasing, False)
        # ステップ入力カーソル
        if self.show_cursor:
            x = self.beat_to_x(self.cursor)
            p.setPen(QPen(QColor("#2BB673"), 2))
            p.drawLine(int(x), RULER_H, int(x), h)
        # 再生位置
        x = self.beat_to_x(self.playhead)
        if x >= KEY_W:
            p.setPen(QPen(QColor("#FFCC00"), 2))
            p.drawLine(int(x), 0, int(x), h)
        # 鍵盤
        self._paint_keys(p, lo, hi, drum)
        # ルーラー
        p.fillRect(0, 0, w, RULER_H, QColor("#262A33"))
        p.setPen(QColor("#C8CCD2"))
        f = QFont(self.font())
        f.setPointSizeF(8.5)
        p.setFont(f)
        bar = int(b0 / bl)
        step = 1 if self.ppb * bl > 40 else (2 if self.ppb * bl > 20 else 4)
        while bar * bl <= b1:
            if bar % step == 0:
                x = self.beat_to_x(bar * bl)
                if x >= KEY_W:
                    p.drawLine(int(x), RULER_H - 8, int(x), RULER_H)
                    p.drawText(int(x) + 3, RULER_H - 9, str(bar + 1))
            bar += 1
        x = self.beat_to_x(self.playhead)
        if x >= KEY_W:
            p.setBrush(QColor("#FFCC00"))
            p.setPen(Qt.NoPen)
            p.drawPolygon([QPointF(x - 6, 0), QPointF(x + 6, 0), QPointF(x, 9)])
        p.fillRect(0, 0, KEY_W, RULER_H, QColor("#262A33"))
        p.setPen(QColor("#9AA0A6"))
        p.drawText(QRectF(0, 0, KEY_W, RULER_H), Qt.AlignCenter, "小節")

    def _note_rect(self, nt: Note) -> QRectF:
        x = self.beat_to_x(nt.start)
        return QRectF(x, self.pitch_to_y(nt.pitch) + 1, max(4.0, nt.length * self.ppb), self.key_h - 2)

    def _paint_keys(self, p: QPainter, lo, hi, drum):
        f = QFont(self.font())
        f.setPointSizeF(7.5)
        p.setFont(f)
        for pi in range(lo, hi + 1):
            y = self.pitch_to_y(pi)
            r = QRectF(0, y, KEY_W, self.key_h)
            if drum:
                p.fillRect(r, QColor("#30353F") if pi in DRUM_NOTES else QColor("#23272E"))
                if pi in DRUM_NOTES:
                    p.setPen(QColor("#E8EAED"))
                    p.drawText(r.adjusted(4, 0, -2, 0), Qt.AlignVCenter | Qt.AlignLeft, DRUM_NOTES[pi])
            else:
                if is_black(pi):
                    p.fillRect(r, QColor("#F0F0F0"))
                    p.fillRect(QRectF(0, y, KEY_W * 0.62, self.key_h), QColor("#16181C"))
                else:
                    p.fillRect(r, QColor("#F4F4F2"))
                p.setPen(QColor("#B8B8B8"))
                p.drawLine(0, int(y + self.key_h), KEY_W, int(y + self.key_h))
                if pi % 12 == 0:
                    p.setPen(QColor("#333333"))
                    p.drawText(r.adjusted(0, 0, -4, 0), Qt.AlignVCenter | Qt.AlignRight, note_label(pi))
        p.setPen(QColor("#3A404C"))
        p.drawLine(KEY_W - 1, RULER_H, KEY_W - 1, self.height())

    # ---- マウス ----
    def _hit(self, pos):
        tr = self.cur_track()
        if not tr:
            return None, None
        for nt in reversed(tr.notes):
            r = self._note_rect(nt)
            if r.contains(pos):
                edge = pos.x() >= r.right() - EDGE and r.width() > EDGE * 2
                return nt, ("resize" if edge else "move")
        return None, None

    def mousePressEvent(self, e):
        self.setFocus()
        pos = e.position()
        tr = self.cur_track()
        if pos.y() < RULER_H:
            if pos.x() > KEY_W:
                b = max(0.0, round(self.x_to_beat(pos.x()) / self.snap) * self.snap)
                self.seek.emit(b)
                self._drag = {"mode": "seek"}
            return
        if pos.x() < KEY_W:
            pi = self.y_to_pitch(pos.y())
            self._start_preview(pi)
            return
        if not tr:
            return
        nt, mode = self._hit(pos)
        if e.button() == Qt.RightButton:
            if nt:
                tr.notes.remove(nt)
                self.selected.discard(id(nt))
                self.changed.emit("音符を削除")
                self.update()
            return
        if nt:
            if e.modifiers() & Qt.ControlModifier:
                if id(nt) in self.selected:
                    self.selected.discard(id(nt))
                else:
                    self.selected.add(id(nt))
            elif id(nt) not in self.selected:
                self.selected = {id(nt)}
            sel = [n for n in tr.notes if id(n) in self.selected]
            self._drag = {"mode": mode, "x0": pos.x(), "y0": pos.y(), "note": nt,
                          "orig": [(n, n.start, n.pitch, n.length) for n in sel], "moved": False}
            self._start_preview(nt.pitch)
        else:
            self.selected.clear()
            b = max(0.0, math.floor(self.x_to_beat(pos.x()) / self.snap) * self.snap)
            pi = self.y_to_pitch(pos.y())
            if not 0 <= pi <= 127:
                return
            nn = Note(round(b, 4), self.note_len, pi, 100)
            tr.notes.append(nn)
            self.selected = {id(nn)}
            self._drag = {"mode": "new", "x0": pos.x(), "note": nn, "moved": True,
                          "orig": [(nn, nn.start, nn.pitch, nn.length)], "y0": pos.y()}
            self._start_preview(pi)
        self.update()

    def mouseMoveEvent(self, e):
        pos = e.position()
        d = self._drag
        if not d:
            nt, mode = self._hit(pos) if pos.x() > KEY_W and pos.y() > RULER_H else (None, None)
            self.setCursor(Qt.SizeHorCursor if mode == "resize" else
                           (Qt.OpenHandCursor if mode == "move" else Qt.CrossCursor))
            return
        if d["mode"] == "seek":
            b = max(0.0, round(self.x_to_beat(pos.x()) / self.snap) * self.snap)
            self.seek.emit(b)
            return
        db = (pos.x() - d["x0"]) / self.ppb
        if d["mode"] in ("resize", "new"):
            for n, s, pi, ln in d["orig"]:
                end = s + ln + db
                end = round(end / self.snap) * self.snap
                n.length = max(self.snap if d["mode"] == "new" else 0.125, end - s)
            d["moved"] = True
        elif d["mode"] == "move":
            dbq = round(db / self.snap) * self.snap
            dp = -int(round((pos.y() - d["y0"]) / self.key_h))
            for n, s, pi, ln in d["orig"]:
                n.start = max(0.0, s + dbq)
                n.pitch = max(0, min(127, pi + dp))
            if dbq != 0 or dp != 0:
                d["moved"] = True
            main = d["note"]
            if self._preview is not None and self._preview != main.pitch:
                self._start_preview(main.pitch)
        self.update()

    def mouseReleaseEvent(self, e):
        d = self._drag
        self._drag = None
        self._stop_preview()
        if d and d.get("moved"):
            tr = self.cur_track()
            if tr:
                tr.sort()
            self.changed.emit({"new": "音符を追加", "move": "音符を移動",
                               "resize": "長さを変更"}.get(d["mode"], "編集"))
        self.update()

    def mouseDoubleClickEvent(self, e):
        nt, _ = self._hit(e.position())
        tr = self.cur_track()
        if nt and tr and self._drag is None:
            tr.notes.remove(nt)
            self.selected.discard(id(nt))
            self.changed.emit("音符を削除")
            self.update()

    def wheelEvent(self, e):
        dy = e.angleDelta().y()
        dx = e.angleDelta().x()
        if e.modifiers() & Qt.ControlModifier:
            self.zoom(1.15 if dy > 0 else 1 / 1.15, e.position().x())
            return
        if e.modifiers() & Qt.ShiftModifier or dx:
            self.sx -= (dx or dy) * 0.8
        else:
            self.sy -= dy * 0.6
        self.clamp()
        self.view_changed.emit()
        self.update()

    def keyPressEvent(self, e):
        tr = self.cur_track()
        k = e.key()
        if not tr:
            return super().keyPressEvent(e)
        sel = [n for n in tr.notes if id(n) in self.selected]
        if k in (Qt.Key_Delete, Qt.Key_Backspace) and sel:
            tr.notes = [n for n in tr.notes if id(n) not in self.selected]
            self.selected.clear()
            self.changed.emit("音符を削除")
        elif k == Qt.Key_A and e.modifiers() & Qt.ControlModifier:
            self.selected = {id(n) for n in tr.notes}
        elif k in (Qt.Key_Up, Qt.Key_Down) and sel:
            d = 12 if e.modifiers() & Qt.ShiftModifier else 1
            d = d if k == Qt.Key_Up else -d
            for n in sel:
                n.pitch = max(0, min(127, n.pitch + d))
            self.changed.emit("音の高さを変更")
        elif k in (Qt.Key_Left, Qt.Key_Right) and sel:
            d = self.snap if k == Qt.Key_Right else -self.snap
            for n in sel:
                n.start = max(0.0, n.start + d)
            tr.sort()
            self.changed.emit("音符を移動")
        else:
            return super().keyPressEvent(e)
        self.update()

    def _start_preview(self, pitch):
        self._stop_preview()
        self._preview = pitch
        self.preview_on.emit(pitch)

    def _stop_preview(self):
        if self._preview is not None:
            self.preview_off.emit(self._preview)
            self._preview = None

    def resizeEvent(self, e):
        self.clamp()
        self.view_changed.emit()
        super().resizeEvent(e)


class PianoRollPanel(QWidget):
    """ピアノロール＋スクロールバー。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.roll = PianoRoll(self)
        self.hbar = QScrollBar(Qt.Horizontal)
        self.vbar = QScrollBar(Qt.Vertical)
        g = QGridLayout(self)
        g.setContentsMargins(0, 0, 0, 0)
        g.setSpacing(0)
        g.addWidget(self.roll, 0, 0)
        g.addWidget(self.vbar, 0, 1)
        g.addWidget(self.hbar, 1, 0)
        self.roll.view_changed.connect(self.sync_bars)
        self.hbar.valueChanged.connect(self._h)
        self.vbar.valueChanged.connect(self._v)
        self._sync = False

    def sync_bars(self):
        r = self.roll
        self._sync = True
        self.hbar.setRange(0, int(max(0, r.content_w() - r.grid_w() + 200)))
        self.hbar.setPageStep(int(r.grid_w()))
        self.hbar.setValue(int(r.sx))
        self.vbar.setRange(0, int(max(0, r.content_h() - r.grid_h())))
        self.vbar.setPageStep(int(r.grid_h()))
        self.vbar.setValue(int(r.sy))
        self._sync = False

    def _h(self, v):
        if not self._sync:
            self.roll.sx = float(v)
            self.roll.update()

    def _v(self, v):
        if not self._sync:
            self.roll.sy = float(v)
            self.roll.update()
