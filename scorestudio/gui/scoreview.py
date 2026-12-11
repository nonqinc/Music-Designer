"""楽譜表示（五線譜）。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QByteArray, QRectF
from PySide6.QtGui import QImage, QPainter, QColor, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QScrollArea, QLabel, QWidget, QVBoxLayout, QFrame


def svg_to_image(svg: str, width: int, dpr: float = 1.0) -> QImage:
    r = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    sz = r.defaultSize()
    if sz.width() <= 0:
        return QImage()
    h = int(sz.height() * width / sz.width())
    img = QImage(int(width * dpr), int(h * dpr), QImage.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(dpr)
    img.fill(QColor("white"))
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    r.render(p, QRectF(0, 0, width, h))
    p.end()
    return img


class ScoreView(QScrollArea):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.inner = QWidget()
        self.inner.setStyleSheet("background: #3A3F4A;")
        self.vl = QVBoxLayout(self.inner)
        self.vl.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        self.vl.setSpacing(16)
        self.msg = QLabel("楽譜を表示するには、このタブを開いてください")
        self.msg.setAlignment(Qt.AlignCenter)
        self.msg.setStyleSheet("color: #E8EAED; background: transparent; font-size: 12pt; padding: 40px;")
        self.vl.addWidget(self.msg)
        self.setWidget(self.inner)
        self.pages: list[QLabel] = []

    def page_width(self) -> int:
        return max(600, min(1400, self.viewport().width() - 40))

    def show_message(self, text: str):
        self.msg.setText(text)
        self.msg.show()

    def set_svgs(self, svgs: list[str]):
        for l in self.pages:
            l.setParent(None)
            l.deleteLater()
        self.pages = []
        self.msg.hide()
        dpr = self.devicePixelRatioF()
        w = self.page_width()
        for s in svgs:
            img = svg_to_image(s, w, dpr)
            lab = QLabel()
            lab.setPixmap(QPixmap.fromImage(img))
            lab.setStyleSheet("background: white; border-radius: 4px;")
            self.vl.addWidget(lab)
            self.pages.append(lab)
