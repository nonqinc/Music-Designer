"""コードの入力ダイアログ・伴奏づくりダイアログ・コード譜（表示と印刷）。"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal, QRectF, QPointF
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QLineEdit,
                               QPushButton, QDialogButtonBox, QComboBox, QCheckBox, QWidget, QFormLayout)

from ..engine import chords as C
from ..engine.model import Song

ACCOMP_INSTRUMENTS = [(0, "ピアノ"), (4, "エレクトリックピアノ"), (25, "アコースティックギター"),
                      (27, "エレキギター（クリーン）"), (48, "ストリングス"), (16, "オルガン"), (89, "シンセパッド")]
BASS_INSTRUMENTS = [(33, "エレキベース（指）"), (32, "ウッドベース"), (38, "シンセベース")]


class ChordDialog(QDialog):
    """コード名を入れる。調に合う候補をボタンで出す。"""

    def __init__(self, song: Song, beat: float, current: str = "", preview=None, parent=None):
        super().__init__(parent)
        self.preview = preview
        bar = int(beat // song.bar_length) + 1
        bt = (beat % song.bar_length) / (4.0 / song.beat_unit) + 1
        self.setWindowTitle("コードを入れる")
        self.result_name: str | None = None
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"{bar} 小節目 {bt:g} 拍目のコード"))
        self.edit = QLineEdit(current)
        self.edit.setPlaceholderText("例：C　Am7　G/B　F#m7-5　Csus4　Cadd9")
        f = self.edit.font()
        f.setPointSize(15)
        self.edit.setFont(f)
        lay.addWidget(self.edit)
        self.msg = QLabel("")
        self.msg.setObjectName("hint")
        lay.addWidget(self.msg)
        lay.addWidget(QLabel("この調でよく使うコード（クリックで入力・試し弾き）:"))
        g = QGridLayout()
        sug = C.suggestions(song.key)
        roman = ["Ⅰ", "Ⅱm", "Ⅲm", "Ⅳ", "Ⅴ", "Ⅵm", "Ⅶdim"]
        for i, name in enumerate(sug):
            b = QPushButton(name)
            b.setMinimumWidth(78)
            if i < 7:
                b.setToolTip(roman[i])
            b.clicked.connect(lambda _=False, n=name: self._pick(n))
            g.addWidget(b, i // 7, i % 7)
        lay.addLayout(g)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("決定")
        bb.button(QDialogButtonBox.Cancel).setText("やめる")
        self.del_b = bb.addButton("このコードを消す", QDialogButtonBox.DestructiveRole)
        self.del_b.setVisible(bool(current))
        self.del_b.clicked.connect(self._delete)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.edit.textChanged.connect(self._check)
        self._check()
        self.edit.setFocus()
        self.edit.selectAll()

    def _pick(self, name):
        self.edit.setText(name)
        if self.preview:
            self.preview(C.voicing(name, 60))

    def _check(self):
        t = self.edit.text().strip()
        if not t:
            self.msg.setText("")
        elif C.is_valid(t):
            self.msg.setText("✓ " + "・".join(C.note_name(pc) for pc in C.pitch_classes(t)))
        else:
            self.msg.setText("⚠ 読めないコード名です（例: C, Am7, G/B）")

    def _ok(self):
        t = self.edit.text().strip()
        if t and not C.is_valid(t):
            self.msg.setText("⚠ 読めないコード名です。直すか、空にして決定すると消えます")
            return
        self.result_name = t
        self.accept()

    def _delete(self):
        self.result_name = ""
        self.accept()


class AccompDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("コードから伴奏を作る")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("入っているコードに合わせて、伴奏とベースの楽器を新しく追加します。"))
        f = QFormLayout()
        self.pattern = QComboBox()
        for k, v in C.PATTERNS.items():
            self.pattern.addItem(v, k)
        self.pattern.setCurrentIndex(1)
        self.inst = QComboBox()
        for p, n in ACCOMP_INSTRUMENTS:
            self.inst.addItem(n, p)
        self.bass = QCheckBox("ベースも作る")
        self.bass.setChecked(True)
        self.bass_inst = QComboBox()
        for p, n in BASS_INSTRUMENTS:
            self.bass_inst.addItem(n, p)
        f.addRow("弾き方", self.pattern)
        f.addRow("楽器", self.inst)
        f.addRow("", self.bass)
        f.addRow("ベースの楽器", self.bass_inst)
        lay.addLayout(f)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("作る")
        bb.button(QDialogButtonBox.Cancel).setText("やめる")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


# ================= コード譜 =================
def chart_bars(song: Song) -> int:
    end = max(song.end_beat() - 0.05, max((c.start for c in song.chords), default=0) + 0.01)
    return max(1, int(-(-end // song.bar_length)))


def chart_rows(song: Song, per_row: int = 4) -> int:
    return -(-chart_bars(song) // per_row)


def paint_chart(p: QPainter, song: Song, rect: QRectF, first_row: int = 0, rows: int | None = None,
                per_row: int = 4, header: bool = True, dark: bool = False, row_h: float | None = None) -> int:
    """コード譜（小節の箱にコード名）を描く。描いた行数を返す。"""
    fg = QColor("#E8EAED") if dark else QColor("#111111")
    sub = QColor("#9AA0A6") if dark else QColor("#555555")
    total_rows = chart_rows(song, per_row)
    y = rect.top()
    unit = rect.width() / 60
    if header:
        f = QFont("Yu Gothic UI")
        f.setPixelSize(int(unit * 2.4))
        f.setBold(True)
        p.setFont(f)
        p.setPen(fg)
        p.drawText(QRectF(rect.left(), y, rect.width(), unit * 3.4), Qt.AlignHCenter | Qt.AlignVCenter, song.title)
        y += unit * 3.6
        f.setBold(False)
        f.setPixelSize(int(unit * 1.2))
        p.setFont(f)
        p.setPen(sub)
        key = C.note_name(C.key_tonic(song.key), song.key)
        p.drawText(QRectF(rect.left(), y, rect.width(), unit * 1.8), Qt.AlignLeft | Qt.AlignVCenter,
                   f"Key = {key}　　♩ = {round(song.tempo)}　　{song.beats_per_bar}/{song.beat_unit}")
        y += unit * 2.6
    rh = row_h or unit * 6.2
    avail = rows if rows is not None else max(1, int((rect.bottom() - y) // rh))
    last = min(total_rows, first_row + avail)
    bar_w = rect.width() / per_row
    segs = sorted(song.chords, key=lambda c: c.start)
    cf = QFont("Arial")
    cf.setPixelSize(int(unit * 2.3))
    cf.setBold(True)
    nf = QFont("Arial")
    nf.setPixelSize(int(unit * 0.95))
    nbars = chart_bars(song)
    for r in range(first_row, last):
        top = y + (r - first_row) * rh
        for c in range(per_row):
            bi = r * per_row + c
            if bi >= nbars:
                if c and bi == nbars:      # 終わりの縦線（二重線）
                    xe = rect.left() + c * bar_w
                    p.setPen(QPen(fg, max(1.0, unit * 0.12)))
                    p.drawLine(QPointF(xe - unit * 0.4, top + rh * 0.12), QPointF(xe - unit * 0.4, top + rh * 0.88))
                break
            x0 = rect.left() + c * bar_w
            box = QRectF(x0, top + rh * 0.12, bar_w, rh * 0.76)
            p.setPen(QPen(fg, max(1.0, unit * 0.12)))
            p.drawLine(QPointF(x0, box.top()), QPointF(x0, box.bottom()))
            if c == per_row - 1 or bi == nbars - 1:
                p.drawLine(QPointF(x0 + bar_w, box.top()), QPointF(x0 + bar_w, box.bottom()))
                if bi == nbars - 1:
                    p.setPen(QPen(fg, max(2.0, unit * 0.35)))
                    p.drawLine(QPointF(x0 + bar_w - unit * 0.3, box.top()), QPointF(x0 + bar_w - unit * 0.3, box.bottom()))
            p.setFont(nf)
            p.setPen(sub)
            p.drawText(QRectF(x0 + unit * 0.4, box.top() - unit * 1.2, bar_w, unit * 1.2),
                       Qt.AlignLeft | Qt.AlignBottom, str(bi + 1))
            a = bi * song.bar_length
            b = a + song.bar_length
            inside = [ch for ch in segs if a - 1e-6 <= ch.start < b - 1e-6]
            prev = song.chord_at(a - 1e-6) if not any(abs(ch.start - a) < 1e-6 for ch in inside) else None
            p.setFont(cf)
            p.setPen(fg)
            if not inside and prev is not None:
                p.setPen(sub)
                p.drawText(box.adjusted(unit * 0.8, 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, "％" if bi else "")
                continue
            for ch in inside:
                fx = (ch.start - a) / song.bar_length
                tr = QRectF(x0 + bar_w * fx + unit * 0.8, box.top(), bar_w * (1 - fx), box.height())
                p.drawText(tr, Qt.AlignLeft | Qt.AlignVCenter, ch.name.replace("#", "♯").replace("b", "♭")
                           if len(ch.name) > 1 and ch.name[1] in "#b" else ch.name)
    return last - first_row


class ChordChart(QWidget):
    """画面上のコード譜。小節をクリックするとコードを入れられる。"""
    bar_clicked = Signal(float)       # クリックした位置の拍

    def __init__(self, ed):
        super().__init__()
        self.ed = ed
        self.per_row = 4
        self.setMinimumHeight(400)
        self.setCursor(Qt.PointingHandCursor)

    @property
    def song(self):
        return self.ed.main.song

    def _rect(self):
        w = min(self.width() - 40, 1100)
        return QRectF((self.width() - w) / 2, 20, w, 100000)

    def sizeHint(self):
        from PySide6.QtCore import QSize
        return QSize(900, 600)

    def refresh(self):
        r = self._rect()
        unit = r.width() / 60
        h = unit * 7 + chart_rows(self.song, self.per_row) * unit * 6.2 + 80
        self.setMinimumHeight(int(h))
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#3A3F4A"))
        r = self._rect()
        page = QRectF(r.left() - 16, 6, r.width() + 32, self.height() - 12)
        p.fillRect(page, QColor("white"))
        paint_chart(p, self.song, r, 0, chart_rows(self.song, self.per_row) + 1, self.per_row)
        p.end()

    def mousePressEvent(self, e):
        r = self._rect()
        unit = r.width() / 60
        y0 = r.top() + unit * 6.2
        rh = unit * 6.2
        row = int((e.position().y() - y0) // rh)
        if row < 0:
            return
        bar_w = r.width() / self.per_row
        col = int((e.position().x() - r.left()) // bar_w)
        if not (0 <= col < self.per_row):
            return
        frac = (e.position().x() - r.left() - col * bar_w) / bar_w
        beat_len = 4.0 / self.song.beat_unit
        bi = row * self.per_row + col
        off = round(frac * self.song.beats_per_bar - 0.35) * beat_len
        off = max(0.0, min(off, self.song.bar_length - beat_len))
        self.bar_clicked.emit(bi * self.song.bar_length + off)
