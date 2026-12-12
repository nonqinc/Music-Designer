"""楽器（トラック）一覧パネル：音色・音量・定位・ミュート/ソロ。"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QPushButton, QLabel,
                               QSlider, QScrollArea, QFrame, QSizePolicy)

from ..engine.model import Song
from .theme import track_color, PANEL, PANEL2, ACCENT


def pan_text(v: float) -> str:
    if abs(v) < 0.02:
        return "中央"
    return f"左 {int(round(-v * 100))}" if v < 0 else f"右 {int(round(v * 100))}"


class TrackRow(QFrame):
    selected = Signal(int)
    edited = Signal(str)          # undo 用
    live_changed = Signal()       # 音量・定位など（再レンダリング用）
    pick_instrument = Signal(int)
    delete = Signal(int)
    edit_lyrics = Signal(int)

    def __init__(self, idx: int, song: Song, parent=None):
        super().__init__(parent)
        self.idx = idx
        self.song = song
        t = song.tracks[idx]
        self.setObjectName("row")
        self.setCursor(Qt.PointingHandCursor)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 6, 6, 6)
        lay.setSpacing(4)
        top = QHBoxLayout()
        self.name = QLineEdit(t.name)
        self.name.setMaximumWidth(150)
        self.name.editingFinished.connect(self._name)
        top.addWidget(self.name)
        self.mute = QPushButton("M")
        self.mute.setCheckable(True)
        self.mute.setChecked(t.mute)
        self.mute.setToolTip("ミュート（この楽器を鳴らさない）")
        self.solo = QPushButton("S")
        self.solo.setCheckable(True)
        self.solo.setChecked(t.solo)
        self.solo.setToolTip("ソロ（この楽器だけ鳴らす）")
        for b in (self.mute, self.solo):
            b.setFixedSize(30, 26)
            b.setStyleSheet("padding: 0px; font-weight: bold;")
        self.mute.toggled.connect(self._mute)
        self.solo.toggled.connect(self._solo)
        top.addWidget(self.mute)
        top.addWidget(self.solo)
        rm = QPushButton("✕")
        rm.setFixedSize(26, 26)
        rm.setStyleSheet("padding: 0px;")
        rm.setToolTip("この楽器を削除")
        rm.clicked.connect(lambda: self.delete.emit(self.idx))
        top.addWidget(rm)
        lay.addLayout(top)

        self.inst = QPushButton("🎵 " + t.display_instrument)
        self.inst.setToolTip("クリックで楽器を変更")
        self.inst.setStyleSheet("text-align: left;")
        self.inst.clicked.connect(lambda: self.pick_instrument.emit(self.idx))
        lay.addWidget(self.inst)
        self.lyr = QPushButton("📝 歌詞を入れる")
        self.lyr.setToolTip("この歌声に歌わせる歌詞を入力")
        self.lyr.clicked.connect(lambda: self.edit_lyrics.emit(self.idx))
        self.lyr.setVisible(bool(t.voice))
        lay.addWidget(self.lyr)

        vol = QHBoxLayout()
        vol.addWidget(QLabel("音量"))
        self.vol = QSlider(Qt.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setValue(int(t.volume * 100))
        self.vol.valueChanged.connect(self._vol)
        self.vol.sliderReleased.connect(lambda: self.edited.emit("音量を変更"))
        vol.addWidget(self.vol)
        self.vol_l = QLabel(f"{int(t.volume*100)}")
        self.vol_l.setFixedWidth(28)
        vol.addWidget(self.vol_l)
        lay.addLayout(vol)

        pan = QHBoxLayout()
        pan.addWidget(QLabel("定位"))
        self.pan = QSlider(Qt.Horizontal)
        self.pan.setRange(-100, 100)
        self.pan.setValue(int(t.pan * 100))
        self.pan.setToolTip("左右の位置（ダブルクリックで中央）")
        self.pan.valueChanged.connect(self._pan)
        self.pan.sliderReleased.connect(lambda: self.edited.emit("定位を変更"))
        self.pan.mouseDoubleClickEvent = lambda e: (self.pan.setValue(0), self.edited.emit("定位を変更"))
        pan.addWidget(self.pan)
        self.pan_l = QLabel(pan_text(t.pan))
        self.pan_l.setFixedWidth(42)
        pan.addWidget(self.pan_l)
        lay.addLayout(pan)
        self.set_active(False)

    @property
    def t(self):
        return self.song.tracks[self.idx]

    def set_active(self, on: bool):
        self._active = on
        self.setStyleSheet(
            f"QFrame#row {{ background: {PANEL2 if on else PANEL}; border-radius: 8px;"
            f" border: 2px solid {ACCENT if on else 'transparent'}; }}")

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(track_color(self.idx))
        p.drawRoundedRect(3, 8, 5, self.height() - 16, 2, 2)

    def mousePressEvent(self, e):
        self.selected.emit(self.idx)
        super().mousePressEvent(e)

    def _name(self):
        if self.name.text().strip() and self.name.text() != self.t.name:
            self.t.name = self.name.text().strip()
            self.edited.emit("名前を変更")

    def _mute(self, v):
        self.t.mute = v
        self.live_changed.emit()
        self.edited.emit("ミュート")

    def _solo(self, v):
        self.t.solo = v
        self.live_changed.emit()
        self.edited.emit("ソロ")

    def _vol(self, v):
        self.t.volume = v / 100
        self.vol_l.setText(str(v))
        self.live_changed.emit()

    def _pan(self, v):
        self.t.pan = v / 100
        self.pan_l.setText(pan_text(self.t.pan))
        self.live_changed.emit()


class TrackPanel(QWidget):
    selected = Signal(int)
    edited = Signal(str)
    live_changed = Signal()
    pick_instrument = Signal(int)
    delete = Signal(int)
    edit_lyrics = Signal(int)
    add = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.song: Song | None = None
        self.current = 0
        self.rows: list[TrackRow] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        hdr = QLabel("楽器")
        hdr.setStyleSheet("font-size: 12pt; font-weight: bold;")
        lay.addWidget(hdr)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setFrameShape(QFrame.NoFrame)
        self.inner = QWidget()
        self.vl = QVBoxLayout(self.inner)
        self.vl.setContentsMargins(0, 0, 4, 0)
        self.vl.setSpacing(6)
        self.vl.addStretch(1)
        self.area.setWidget(self.inner)
        lay.addWidget(self.area, 1)
        addb = QPushButton("＋ 楽器を追加")
        addb.setObjectName("big")
        self.add_b = addb
        addb.clicked.connect(self.add.emit)
        lay.addWidget(addb)
        self.setMinimumWidth(270)
        self.setMaximumWidth(320)

    def set_song(self, song: Song, current: int = 0):
        self.song = song
        for r in self.rows:
            r.setParent(None)
            r.deleteLater()
        self.rows = []
        for i in range(len(song.tracks)):
            r = TrackRow(i, song)
            r.selected.connect(self.select)
            r.edited.connect(self.edited)
            r.live_changed.connect(self.live_changed)
            r.pick_instrument.connect(self.pick_instrument)
            r.delete.connect(self.delete)
            r.edit_lyrics.connect(self.edit_lyrics)
            self.vl.insertWidget(self.vl.count() - 1, r)
            self.rows.append(r)
        self.current = max(0, min(current, len(self.rows) - 1))
        self._mark()

    def select(self, i: int):
        self.current = i
        self._mark()
        self.selected.emit(i)

    def _mark(self):
        for j, r in enumerate(self.rows):
            r.set_active(j == self.current)
