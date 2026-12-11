"""印刷・PDF 書き出し（A4）。楽譜（全パート／パート譜）とコード譜。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QByteArray, QRectF, QMarginsF, QSizeF
from PySide6.QtGui import QPainter, QPageLayout, QPageSize, QColor, QFont, QPdfWriter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QRadioButton,
                               QButtonGroup, QPushButton, QFileDialog, QMessageBox, QProgressDialog)

from ..engine import notation as N
from ..engine.model import Song
from . import workers
from .chordui import paint_chart, chart_rows


def _layout(landscape: bool) -> QPageLayout:
    return QPageLayout(QPageSize(QPageSize.A4), QPageLayout.Landscape if landscape else QPageLayout.Portrait,
                       QMarginsF(8, 8, 8, 10), QPageLayout.Millimeter)


def paint_document(device, song: Song, kind: str, svgs: list[str], landscape: bool = False,
                   title_note: str = "") -> int:
    """device（QPrinter / QPdfWriter）へページを描く。描いたページ数を返す。"""
    p = QPainter(device)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    full = QRectF(p.viewport())
    foot_h = full.height() * 0.03
    area = QRectF(full.left(), full.top(), full.width(), full.height() - foot_h)
    pages = 0

    def footer(i, n):
        f = QFont("Yu Gothic UI")
        f.setPixelSize(max(8, int(foot_h * 0.45)))
        p.setFont(f)
        p.setPen(QColor("#444444"))
        p.drawText(QRectF(full.left(), full.bottom() - foot_h, full.width(), foot_h),
                   Qt.AlignHCenter | Qt.AlignVCenter, f"{song.title}{title_note}　{i} / {n}")

    if kind == "chart":
        total = chart_rows(song)
        unit = area.width() / 60
        row_h = unit * 6.2
        first = 0
        # 1 ページ目は見出しの分だけ行が少ない
        per_first = max(1, int((area.height() - unit * 6.2) // row_h))
        per_next = max(1, int(area.height() // row_h))
        n = 1 + max(0, -(-(total - per_first) // per_next))
        page = 0
        while first < total or page == 0:
            if page:
                device.newPage()
            rows = per_first if page == 0 else per_next
            drawn = paint_chart(p, song, area, first, rows, header=(page == 0))
            page += 1
            footer(page, n)
            first += max(1, drawn)
        pages = page
    else:
        n = len(svgs)
        for i, svg in enumerate(svgs):
            if i:
                device.newPage()
            r = QSvgRenderer(QByteArray(svg.encode("utf-8")))
            sz = r.defaultSize()
            if sz.width() > 0:
                k = min(area.width() / sz.width(), area.height() / sz.height())
                w, h = sz.width() * k, sz.height() * k
                r.render(p, QRectF(area.left() + (area.width() - w) / 2, area.top(), w, h))
            footer(i + 1, n)
        pages = n
    p.end()
    return pages


def write_pdf(path: str, song: Song, kind: str, svgs: list[str], landscape: bool = False,
              title_note: str = "") -> int:
    w = QPdfWriter(str(path))
    w.setResolution(300)
    w.setPageLayout(_layout(landscape))
    w.setTitle(song.title)
    w.setCreator("Music Designer")
    return paint_document(w, song, kind, svgs, landscape, title_note)


def make_svgs(song: Song, kind: str, track: int | None, size: str, landscape: bool,
              progress=None, cancel=None) -> list[str]:
    if kind == "chart":
        return []
    return [N.svg_for_qt(s) for s in N.render_print_pages(song, track if kind == "part" else None, size, landscape)]


class PrintDialog(QDialog):
    """何を・どの大きさで印刷するか選び、プレビュー（印刷）か PDF 保存へ。"""

    def __init__(self, main, pdf_first: bool = False):
        super().__init__(main)
        self.main = main
        self.setWindowTitle("印刷・PDF")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("<b>何を印刷しますか？</b>"))
        self.g = QButtonGroup(self)
        self.r_score = QRadioButton("すべての楽器の楽譜（スコア）")
        self.r_part = QRadioButton("1つの楽器だけ（パート譜）")
        self.r_chart = QRadioButton("コード譜（小節ごとのコード表）")
        self.r_score.setChecked(True)
        for i, r in enumerate((self.r_score, self.r_part, self.r_chart)):
            self.g.addButton(r, i)
            lay.addWidget(r)
        h = QHBoxLayout()
        h.addSpacing(24)
        h.addWidget(QLabel("楽器:"))
        self.track = QComboBox()
        for i, t in enumerate(main.song.tracks):
            self.track.addItem(f"{t.name}（{t.display_instrument}）", i)
        cur = getattr(main.tracks, "current", 0)
        self.track.setCurrentIndex(max(0, min(cur, self.track.count() - 1)))
        h.addWidget(self.track, 1)
        lay.addLayout(h)
        if not main.song.chords:
            self.r_chart.setEnabled(False)
            self.r_chart.setText("コード譜（コードが入っていません）")
        h2 = QHBoxLayout()
        h2.addWidget(QLabel("楽譜の大きさ:"))
        self.size = QComboBox()
        for k, v in (("small", "小さめ（たくさん入る）"), ("normal", "標準"), ("large", "大きめ（見やすい）")):
            self.size.addItem(v, k)
        self.size.setCurrentIndex(1)
        h2.addWidget(self.size)
        h2.addSpacing(12)
        h2.addWidget(QLabel("用紙:"))
        self.orient = QComboBox()
        self.orient.addItem("A4 縦", False)
        self.orient.addItem("A4 横", True)
        h2.addWidget(self.orient)
        h2.addStretch(1)
        lay.addLayout(h2)
        b = QHBoxLayout()
        self.b_print = QPushButton("🖨 印刷する（プレビュー）")
        self.b_pdf = QPushButton("📄 PDFに保存")
        close = QPushButton("閉じる")
        self.b_print.clicked.connect(lambda: self.run("print"))
        self.b_pdf.clicked.connect(lambda: self.run("pdf"))
        close.clicked.connect(self.reject)
        b.addWidget(self.b_print)
        b.addWidget(self.b_pdf)
        b.addStretch(1)
        b.addWidget(close)
        lay.addLayout(b)
        (self.b_pdf if pdf_first else self.b_print).setDefault(True)
        self.g.idToggled.connect(lambda *_: self.track.setEnabled(self.r_part.isChecked()))
        self.track.setEnabled(False)

    def options(self):
        kind = {0: "score", 1: "part", 2: "chart"}[self.g.checkedId()]
        return kind, self.track.currentData(), self.size.currentData(), self.orient.currentData()

    def run(self, how: str):
        kind, track, size, land = self.options()
        song = self.main.song.clone()
        note = f"（{song.tracks[track].name}）" if kind == "part" and track is not None else ""
        if how == "pdf":
            base = Path(self.main.settings.last_dir or Path.home()) / f"{song.title}{note}.pdf"
            path, _ = QFileDialog.getSaveFileName(self, "PDFに保存", str(base), "PDF (*.pdf)")
            if not path:
                return
            if not path.lower().endswith(".pdf"):
                path += ".pdf"
            self.main.settings.last_dir = str(Path(path).parent)
        prog = QProgressDialog("楽譜をページに割り付けています…", None, 0, 0, self)
        prog.setWindowModality(Qt.WindowModal)
        prog.setMinimumDuration(300)

        def done(svgs):
            prog.close()
            if how == "pdf":
                try:
                    n = write_pdf(path, song, kind, svgs, land, note)
                except Exception as e:
                    QMessageBox.warning(self, "PDF", f"保存できませんでした\n{e}")
                    return
                QMessageBox.information(self, "PDF", f"{n} ページの PDF を保存しました。\n{path}")
                self.accept()
            else:
                self._preview(song, kind, svgs, land, note)

        workers.start(self, make_svgs, song, kind, track, size, land, on_done=done,
                      on_fail=lambda m: (prog.close(), m and QMessageBox.warning(self, "印刷", m)))

    def _preview(self, song, kind, svgs, land, note):
        from PySide6.QtPrintSupport import QPrinter, QPrintPreviewDialog
        pr = QPrinter(QPrinter.HighResolution)
        pr.setPageLayout(_layout(land))
        pr.setDocName(song.title)
        dlg = QPrintPreviewDialog(pr, self)
        dlg.setWindowTitle("印刷プレビュー（左上のプリンターのボタンで印刷）")
        dlg.paintRequested.connect(lambda printer: paint_document(printer, song, kind, svgs, land, note))
        dlg.resize(900, 1000)
        dlg.exec()
