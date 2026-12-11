"""五線譜エディタ：楽譜を見ながら、クリックで音符を置く・動かす・消す。

表示は Verovio の SVG。その中の位置情報（scorelayout）から、クリック位置 → 小節・音高・時刻を割り出す。
編集は engine.scoreedit が曲データを直接書き換え、MainWindow が元に戻す履歴に積む。
"""
from __future__ import annotations

from fractions import Fraction

from PySide6.QtCore import Qt, Signal, QPointF, QRectF, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QBrush, QPixmap, QKeySequence
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QScrollArea, QLabel, QPushButton,
                               QButtonGroup, QComboBox, QFrame, QSizePolicy)

from ..engine import notation as N, scorelayout as L, scoreedit as E
from ..engine.instruments import DRUM_NOTES
from . import workers
from .scoreview import svg_to_image
from .theme import track_color

SEL = QColor("#4F8CFF")
GHOST = QColor(79, 140, 255, 150)


class Page:
    def __init__(self, svg: str, lay: L.Layout):
        self.svg, self.lay = svg, lay
        self.pix: QPixmap | None = None
        self.w = self.h = 0
        self.y0 = 0


class Canvas(QWidget):
    """楽譜ページの絵と、その上のカーソル・選択表示。"""
    clicked = Signal(object, float, float, object)       # (Page, 内部x, 内部y, 修飾キー)
    moved = Signal(object, float, float)
    released = Signal(object, float, float)
    pressed_at = Signal(object, float, float, object)

    def __init__(self, ed: "ScoreEditor"):
        super().__init__()
        self.ed = ed
        self.pages: list[Page] = []
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setStyleSheet("background: #3A3F4A;")
        self.margin = 16
        self.ghost: tuple | None = None      # (page, x, y, 頭の種類)
        self.playx: tuple | None = None
        self.drag = False

    def set_pages(self, pages: list[Page], width: int):
        self.pages = pages
        dpr = self.devicePixelRatioF()
        y = self.margin
        for p in pages:
            img = svg_to_image(p.svg, width, dpr)
            p.pix = QPixmap.fromImage(img)
            p.w, p.h = width, int(img.height() / dpr)
            p.lay.k = width / p.lay.iw
            p.y0 = y
            y += p.h + self.margin
        self.setMinimumSize(width + self.margin * 2, y)
        self.resize(max(self.width(), width + self.margin * 2), y)
        self.update()

    def page_at(self, pos: QPointF):
        for p in self.pages:
            if p.y0 <= pos.y() <= p.y0 + p.h:
                return p
        return self.pages[-1] if self.pages else None

    def _x0(self, p: Page) -> float:
        return max(self.margin, (self.width() - p.w) / 2)

    def to_internal(self, p: Page, pos: QPointF):
        return p.lay.unpx(pos.x() - self._x0(p), pos.y() - p.y0)

    def to_screen(self, p: Page, x: float, y: float):
        X, Y = p.lay.px(x, y)
        return X + self._x0(p), Y + p.y0

    # ---- 描画 ----
    def paintEvent(self, ev):
        pt = QPainter(self)
        pt.setRenderHint(QPainter.Antialiasing)
        pt.fillRect(self.rect(), QColor("#3A3F4A"))
        for p in self.pages:
            x0 = self._x0(p)
            pt.fillRect(QRectF(x0, p.y0, p.w, p.h), QColor("white"))
            if p.pix:
                pt.drawPixmap(QPointF(x0, p.y0), p.pix)
            self._overlay(pt, p)
        pt.end()

    def _overlay(self, pt: QPainter, p: Page):
        lay, ed = p.lay, self.ed
        sp_px = lambda b: b.sp * lay.k
        # 選択
        for eid, e in lay.elems.items():
            info = ed.idmap.get(eid)
            if not info or e.kind != "note":
                continue
            keys = info.get("keys", [])
            if any(k in ed.sel for k in keys):
                X, Y = self.to_screen(p, e.x, e.y)
                b = lay.box_for(e.measure, e.staff)
                r = (sp_px(b) if b else 7) * 0.8
                pt.setPen(QPen(SEL, 2))
                pt.setBrush(QBrush(QColor(79, 140, 255, 90)))
                pt.drawEllipse(QPointF(X, Y), r * 0.95, r * 0.75)
        # 入力カーソル（置く位置の見本）
        if self.ghost and self.ghost[0] is p:
            _, x, y, kind = self.ghost
            X, Y = self.to_screen(p, x, y)
            b = lay.box_at(x, y)
            r = (sp_px(b) if b else 8) * 0.55
            pt.setPen(Qt.NoPen)
            pt.setBrush(QBrush(GHOST))
            if kind == "rest":
                pt.drawRect(QRectF(X - r, Y - r * 0.4, r * 2, r * 0.8))
            else:
                pt.drawEllipse(QPointF(X, Y), r * 1.05, r * 0.78)
            if kind == "note" and b:      # 加線
                pt.setPen(QPen(QColor(79, 140, 255, 170), 1.4))
                step = round((b.bottom - y) / (b.sp / 2))
                if step < 0:
                    for s in range(-2, step - 1, -2):
                        yy = self.to_screen(p, x, L.y_of_step(b, s))[1]
                        pt.drawLine(QPointF(X - r * 1.5, yy), QPointF(X + r * 1.5, yy))
                elif step > 8:
                    for s in range(10, step + 1, 2):
                        yy = self.to_screen(p, x, L.y_of_step(b, s))[1]
                        pt.drawLine(QPointF(X - r * 1.5, yy), QPointF(X + r * 1.5, yy))
        # 再生位置
        if self.playx and self.playx[0] is p:
            _, x, y0, y1 = self.playx
            X, Y0 = self.to_screen(p, x, y0)
            _, Y1 = self.to_screen(p, x, y1)
            pt.setPen(QPen(QColor("#2BB673"), 2))
            pt.drawLine(QPointF(X, Y0), QPointF(X, Y1))
        # 範囲ドラッグ
        if ed.rubber is not None and ed.rubber[0] is p:
            _, a, b = ed.rubber
            pt.setPen(QPen(SEL, 1, Qt.DashLine))
            pt.setBrush(QBrush(QColor(79, 140, 255, 40)))
            pt.drawRect(QRectF(QPointF(*a), QPointF(*b)).normalized())

    # ---- マウス ----
    def mousePressEvent(self, e):
        self.setFocus()
        p = self.page_at(e.position())
        if p and e.button() == Qt.LeftButton:
            x, y = self.to_internal(p, e.position())
            self.pressed_at.emit(p, x, y, e.modifiers())
            self.drag = True

    def mouseMoveEvent(self, e):
        p = self.page_at(e.position())
        if p:
            x, y = self.to_internal(p, e.position())
            self.moved.emit(p, x, y)

    def mouseReleaseEvent(self, e):
        p = self.page_at(e.position())
        if p and e.button() == Qt.LeftButton and self.drag:
            x, y = self.to_internal(p, e.position())
            self.released.emit(p, x, y)
        self.drag = False

    def leaveEvent(self, e):
        self.ghost = None
        self.update()

    def keyPressEvent(self, e):
        self.ed.key_pressed(e)


LEN_BTNS = [("w", "𝅝 全"), ("h", "𝅗𝅥 2分"), ("q", "♩ 4分"), ("e", "♪ 8分"), ("s", "𝅘𝅥𝅯 16分"), ("t", "32分")]
CLEF_CHOICES = [("auto", "自動"), ("treble", "ト音記号"), ("bass", "ヘ音記号"), ("grand", "大譜表（ピアノ）"),
                ("alto", "ハ音記号(ア)"), ("tenor", "ハ音記号(テ)"), ("treble8", "ギター(8vb)")]


class ScoreEditor(QWidget):
    edited = Signal(str)               # 曲を書き換えた（元に戻す用の説明）
    preview = Signal(int, int)         # (トラック番号, 音高) 試し弾き
    status = Signal(str)
    track_picked = Signal(int)

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.idmap: dict = {}
        self.staffs: list = []
        self.sel: set = set()
        self.mode = "input"             # input / select / rest
        self.base, self.dot, self.triplet = "q", False, False
        self.voice = 1
        self.rubber = None
        self.clip: dict = {}
        self.cursor_t = 0.0
        self._render = None
        self._again = False
        self._stale = False
        self._press = None
        self._last_w = 0
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._toolbar())
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(False)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.canvas = Canvas(self)
        self.scroll.setWidget(self.canvas)
        lay.addWidget(self.scroll, 1)
        from .chordui import ChordChart
        self.chart = ChordChart(self)
        self.chart.bar_clicked.connect(self.edit_chord_at)
        self.chart_scroll = QScrollArea()
        self.chart_scroll.setWidgetResizable(True)
        self.chart_scroll.setFrameShape(QFrame.NoFrame)
        self.chart_scroll.setWidget(self.chart)
        self.chart_scroll.hide()
        lay.addWidget(self.chart_scroll, 1)
        self.view = "staff"
        self.msg = QLabel("")
        self.msg.setAlignment(Qt.AlignCenter)
        self.msg.setStyleSheet("color:#E8EAED; background:#3A3F4A; font-size:12pt; padding:30px;")
        lay.addWidget(self.msg)
        self.msg.hide()
        self.canvas.pressed_at.connect(self._press_at)
        self.canvas.moved.connect(self._move_to)
        self.canvas.released.connect(self._release_at)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._do_render)

    # ================= ツールバー =================
    def _toolbar(self) -> QWidget:
        w = QWidget()
        w.setObjectName("scoreBar")
        w.setStyleSheet("#scoreBar { background:#262A33; }")
        v = QVBoxLayout(w)
        v.setContentsMargins(8, 4, 8, 4)
        v.setSpacing(4)
        r1, r2 = QHBoxLayout(), QHBoxLayout()
        v.addLayout(r1)
        v.addLayout(r2)

        def btn(text, tip, checkable=False, slot=None, group=None):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.setCheckable(checkable)
            b.setFocusPolicy(Qt.NoFocus)
            if group is not None:
                group.addButton(b)
            if slot:
                b.clicked.connect(slot)
            return b

        self.mode_g = QButtonGroup(self)
        self.mode_g.setExclusive(True)
        self.b_input = btn("✏ 音符を置く", "楽譜をクリックして音符を置く（Nキー）", True, lambda: self.set_mode("input"), self.mode_g)
        self.b_select = btn("☝ 選ぶ・動かす", "音符を選ぶ／ドラッグで動かす（Vキー）", True, lambda: self.set_mode("select"), self.mode_g)
        self.b_rest = btn("𝄽 休符", "クリックした場所を休符にする（Rキー）", True, lambda: self.set_mode("rest"), self.mode_g)
        self.b_chord = btn("🎸 コード", "クリックした場所にコード名を入れる（Kキー）", True, lambda: self.set_mode("chord"), self.mode_g)
        self.b_input.setChecked(True)
        for b in (self.b_input, self.b_select, self.b_rest, self.b_chord):
            r1.addWidget(b)
        r1.addSpacing(12)
        self.len_g = QButtonGroup(self)
        self.len_g.setExclusive(True)
        self.len_b = {}
        for k, label in LEN_BTNS:
            b = btn(label, "音の長さ（数字キー 1〜5）", True, lambda _=False, k=k: self.set_base(k), self.len_g)
            self.len_b[k] = b
            r1.addWidget(b)
        self.len_b["q"].setChecked(True)
        self.b_dot = btn("・付点", "付点（.キー）", True, lambda: self._flag("dot"))
        self.b_trip = btn("③ 3連", "3連符（Tキー）", True, lambda: self._flag("triplet"))
        r1.addWidget(self.b_dot)
        r1.addWidget(self.b_trip)
        r1.addStretch(1)
        self.info = QLabel("")
        self.info.setObjectName("hint")
        r1.addWidget(self.info)

        self.b_sharp = btn("♯", "半音上げる／♯で書く", False, lambda: self.apply("sharp"))
        self.b_flat = btn("♭", "半音下げる／♭で書く", False, lambda: self.apply("flat"))
        self.b_nat = btn("♮", "ナチュラル（元の音に戻す）", False, lambda: self.apply("natural"))
        self.b_v1 = btn("声部1", "上の声部（上向きの棒）", True, lambda: self.apply("v1"))
        self.b_v2 = btn("声部2", "下の声部（下向きの棒）。同じ段に2つの旋律を書くとき", True, lambda: self.apply("v2"))
        self.b_flip = btn("↕ 上下の段", "大譜表で、上の段／下の段を入れ替える（Tabキー）", False, lambda: self.apply("flip"))
        self.b_del = btn("🗑 削除", "選んだ音符を消す（Deleteキー）", False, lambda: self.apply("delete"))
        for b in (self.b_sharp, self.b_flat, self.b_nat):
            r2.addWidget(b)
        r2.addSpacing(10)
        for b in (self.b_v1, self.b_v2, self.b_flip, self.b_del):
            r2.addWidget(b)
        r2.addSpacing(12)
        r2.addWidget(QLabel("この楽器の五線:"))
        self.clef_c = QComboBox()
        self.clef_c.setFocusPolicy(Qt.NoFocus)
        for k, lab in CLEF_CHOICES:
            self.clef_c.addItem(lab, k)
        self.clef_c.activated.connect(self._clef_chosen)
        r2.addWidget(self.clef_c)
        r2.addSpacing(12)
        self.b_auto = btn("✨ コードを自動で付ける", "今の音符からコードを推定して入れる", False, self.auto_chords)
        self.b_acc = btn("🎹 伴奏を作る", "入っているコードから伴奏・ベースを作る", False, self.make_accomp)
        r2.addWidget(self.b_auto)
        r2.addWidget(self.b_acc)
        r2.addSpacing(12)
        self.view_g = QButtonGroup(self)
        self.b_vstaff = btn("五線譜", "五線譜で表示・編集", True, lambda: self.set_view("staff"), self.view_g)
        self.b_vchart = btn("コード譜", "小節ごとのコード表で表示・編集", True, lambda: self.set_view("chart"), self.view_g)
        self.b_vstaff.setChecked(True)
        r2.addWidget(self.b_vstaff)
        r2.addWidget(self.b_vchart)
        r2.addStretch(1)
        self.hint = QLabel("クリック＝置く ／ ↑↓＝高さ ／ Delete＝削除")
        self.hint.setObjectName("hint")
        r2.addWidget(self.hint)
        return w

    # ================= 状態 =================
    def set_mode(self, m: str):
        self.mode = m
        {"input": self.b_input, "select": self.b_select, "rest": self.b_rest, "chord": self.b_chord}[m].setChecked(True)
        self.canvas.setCursor(Qt.CrossCursor if m != "select" else Qt.ArrowCursor)
        self.canvas.ghost = None
        self.canvas.update()

    def set_base(self, k: str):
        self.base = k
        self.len_b[k].setChecked(True)
        if self.sel:
            self._apply_length()
        self._update_info()

    def _flag(self, which: str):
        if which == "dot":
            self.dot = self.b_dot.isChecked()
            if self.dot:
                self.triplet = False
                self.b_trip.setChecked(False)
        else:
            self.triplet = self.b_trip.isChecked()
            if self.triplet:
                self.dot = False
                self.b_dot.setChecked(False)
        if self.sel:
            self._apply_length()
        self._update_info()

    def cur_len(self) -> float:
        return E.length_value(self.base, self.dot, self.triplet)

    def grid(self) -> float:
        return max(E.GRID_MIN, min(self.cur_len(), 1.0)) if not self.triplet else self.cur_len()

    def _update_info(self):
        self.info.setText(f"長さ: {self.cur_len():g} 拍")

    @property
    def song(self):
        return self.main.song

    # ================= 描画の更新 =================
    # ================= コード =================
    def set_view(self, v: str):
        self.view = v
        (self.b_vstaff if v == "staff" else self.b_vchart).setChecked(True)
        if v == "chart":
            self.scroll.hide()
            self.msg.hide()
            self.chart.refresh()
            self.chart_scroll.show()
        else:
            self.chart_scroll.hide()
            self.scroll.show()
            self.refresh()

    def edit_chord_at(self, beat: float):
        from .chordui import ChordDialog
        cur = next((c.name for c in self.song.chords if abs(c.start - beat) < 1e-6), "")
        dlg = ChordDialog(self.song, beat, cur, self._preview_chord, self)
        if dlg.exec() and dlg.result_name is not None:
            from ..engine import chords as C
            name = C.normalize(dlg.result_name, self.song.key) if dlg.result_name else ""
            self.song.set_chord(beat, name)
            self.edited.emit("コードを入れる" if name else "コードを消す")
            self.chart.refresh()

    def _preview_chord(self, pitches):
        ti = self._cur_track()
        for p in pitches:
            self.preview.emit(ti if ti is not None else 0, p)

    def auto_chords(self):
        from PySide6.QtWidgets import QMessageBox
        from ..engine import chords as C
        found = C.detect(self.song)
        if not found:
            QMessageBox.information(self, "コード", "音符がないため、コードを決められませんでした。")
            return
        if self.song.chords and QMessageBox.question(
                self, "コード", "今入っているコードを、自動で決めたコードに置き換えますか？") != QMessageBox.Yes:
            return
        self.song.chords = found
        self.edited.emit("コードを自動で付ける")
        self.chart.refresh()
        self.status.emit(f"{len(found)} 個のコードを付けました（コード譜で確認・修正できます）")

    def make_accomp(self):
        from PySide6.QtWidgets import QMessageBox
        from ..engine import chords as C
        from ..engine.model import Track
        from .chordui import AccompDialog
        if not C.segments(self.song):
            QMessageBox.information(self, "伴奏", "先にコードを入れてください（「🎸 コード」か「✨ コードを自動で付ける」）。")
            return
        dlg = AccompDialog(self)
        if not dlg.exec():
            return
        pat = dlg.pattern.currentData()
        prog = dlg.inst.currentData()
        ch, bs = C.accompaniment(self.song, pat, dlg.bass.isChecked(), 60 if prog in (25, 27) else 62)
        t = Track(name=f"伴奏（{dlg.pattern.currentText().split('（')[0]}）", program=prog, volume=0.65)
        t.notes = ch
        self.song.tracks.append(t)
        if bs:
            b = Track(name="ベース（伴奏）", program=dlg.bass_inst.currentData(), volume=0.8)
            b.notes = bs
            self.song.tracks.append(b)
        self.main.tracks.set_song(self.song, len(self.song.tracks) - 1)
        self.edited.emit("伴奏を作る")
        self.status.emit("伴奏を追加しました。楽器の音量や種類は左の一覧で変えられます")

    def show_message(self, text: str):
        self.msg.setText(text)
        self.msg.show()
        self.scroll.hide()

    def refresh(self):
        """曲が変わった → 少し待ってから楽譜を作り直す。"""
        if getattr(self, "view", "staff") == "chart":
            self.chart.refresh()
        self._stale = True
        self._timer.start(60)

    def _do_render(self):
        if not self.song.tracks:
            self.show_message("楽器がありません。「＋ 楽器を追加」で追加してください。")
            return
        if self._render is not None:
            self._again = True
            return
        song = self.song.clone()
        width = self._width()
        self._last_w = width
        self._pending_sel = set(self.sel)

        def job(progress=None, cancel=None):
            pages, idmap, staffs = N.render_editor(song, width)
            out = []
            m0 = 0
            for s in pages:
                lay = L.parse(s, m0)
                m0 += lay.nmeasures
                out.append((N.svg_for_qt(s), lay))
            return out, idmap, staffs

        self._render = workers.start(self, job, on_done=self._rendered, on_fail=self._render_failed)

    def _width(self) -> int:
        return max(700, min(1500, self.scroll.viewport().width() - 40))

    def _rendered(self, res):
        self._render = None
        pages_raw, idmap, staffs = res
        self.idmap, self.staffs = idmap, staffs
        self.msg.hide()
        if self.view == "staff":
            self.scroll.show()
        pages = [Page(svg, lay) for svg, lay in pages_raw]
        self.canvas.set_pages(pages, self._last_w)
        live = {k for i in idmap.values() for k in i.get("keys", [])}
        self.sel &= live
        self._stale = False
        self.canvas.update()
        self._sync_ui()
        if self._again:
            self._again = False
            self._timer.start(30)

    def _render_failed(self, m):
        self._render = None
        self.show_message("楽譜を作れませんでした\n" + m)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.canvas.pages and abs(self._width() - self._last_w) > 60:
            self.refresh()

    # ================= マウス操作 =================
    def _staff_info(self, page: Page, x: float, y: float):
        b = page.lay.box_at(x, y)
        if b is None or b.staff >= len(self.staffs):
            return None
        ti, st, cname = self.staffs[b.staff]
        return b, ti, st, cname

    def _target(self, page: Page, x: float, y: float):
        """クリック位置 → (トラック, 段, 時刻, 音高 or None, 位置)。"""
        si = self._staff_info(page, x, y)
        if si is None:
            return None
        b, ti, st, cname = si
        tr = self.song.tracks[ti]
        bar = Fraction(self.song.bar_length).limit_denominator(48)
        t = page.lay.time_at(x, b.measure, self.idmap, bar)
        t = E.snap(t, self.grid())
        lo = float(bar * b.measure)
        t = max(lo, min(t, lo + float(bar) - self.grid() * 0.5)) if True else t
        if tr.drum:
            step = round((b.bottom - y) / (b.sp / 2))
            pitch = L.drum_at(step)
        else:
            pitch, step = L.pitch_at(b, y, cname, self.song.key)
        return b, ti, st, t, pitch, step

    def _ghost(self, page, x, y):
        tg = self._target(page, x, y)
        if tg is None or self.mode == "select":
            self.canvas.ghost = None
        else:
            b, ti, st, t, pitch, step = tg
            r = page.lay.x_at(t, b.staff, self.idmap, Fraction(self.song.bar_length).limit_denominator(48))
            gx = r[0] if r else x
            gy = L.y_of_step(b, step) if self.mode == "input" else (b.top + b.bottom) / 2
            self.canvas.ghost = (page, gx, gy, "note" if self.mode == "input" else "rest")
            if self.mode == "input":
                nm = DRUM_NOTES.get(pitch, "") if self.song.tracks[ti].drum else ""
                from ..engine.instruments import note_label
                self.status.emit(f"{note_label(pitch)}  {nm}  ／  {t:.3g} 拍目".replace("  ／", " ／"))
        self.canvas.update()

    def _move_to(self, page, x, y):
        if self._press and self._press["kind"] == "drag":
            self._drag_to(page, x, y)
            return
        if self._press and self._press["kind"] == "rubber":
            a = self._press["a"]
            X, Y = self.canvas.to_screen(page, x, y)
            self.rubber = (page, a, (X, Y))
            self.canvas.update()
            return
        self._ghost(page, x, y)

    def _press_at(self, page: Page, x: float, y: float, mods):
        e = page.lay.elem_at(x, y, ("note",))
        add = bool(mods & (Qt.ControlModifier | Qt.ShiftModifier))
        if e is not None:
            info = self.idmap.get(e.id, {})
            keys = set(info.get("keys", []))
            if add:
                self.sel ^= keys
            elif not (keys <= self.sel):
                self.sel = set(keys)
            ti = info.get("track", 0)
            self.track_picked.emit(ti)
            self._press = {"kind": "drag", "page": page, "x": x, "y": y, "moved": False,
                           "start": [(k, self._note_pos(page, k)) for k in self.sel]}
            self._sync_ui()
            self.canvas.update()
            if info.get("pitch") is not None and not self.song.tracks[ti].drum:
                self.preview.emit(ti, info["pitch"])
            return
        if self.mode == "select":
            if not add:
                self.sel = set()
            X, Y = self.canvas.to_screen(page, x, y)
            self._press = {"kind": "rubber", "page": page, "a": (X, Y), "add": add}
            self.rubber = (page, (X, Y), (X, Y))
            self._sync_ui()
            self.canvas.update()
            return
        tg = self._target(page, x, y)
        if tg is None:
            self.sel = set()
            self._sync_ui()
            self.canvas.update()
            return
        b, ti, st, t, pitch, step = tg
        self.track_picked.emit(ti)
        self.cursor_t = t
        if self.mode == "chord":
            beat = 4.0 / self.song.beat_unit
            self.edit_chord_at(E.snap(t, beat) if self.grid() >= beat else E.snap(t, beat / 2))
            return
        if self.mode == "rest":
            n = E.make_rest(self.song, ti, st, t, self.cur_len(), self.voice)
            self.sel = set()
            if n:
                self.edited.emit("休符にする")
            return
        k = E.add_note(self.song, ti, st, t, pitch, self.cur_len(), self.voice)
        if k:
            self.sel = {k}
            self.preview.emit(ti, pitch)
            self.edited.emit("楽譜で音符を置く")
        self._sync_ui()

    def _note_pos(self, page, key):
        for eid, e in page.lay.elems.items():
            info = self.idmap.get(eid)
            if info and key in info.get("keys", []):
                return e.x, e.y
        return None

    def _drag_to(self, page, x, y):
        pr = self._press
        if not pr:
            return
        if abs(x - pr["x"]) + abs(y - pr["y"]) > 120:
            pr["moved"] = True
        if pr["moved"]:
            tg = self._target(page, x, y)
            if tg:
                b, ti, st, t, pitch, step = tg
                r = page.lay.x_at(t, b.staff, self.idmap, Fraction(self.song.bar_length).limit_denominator(48))
                self.canvas.ghost = (page, r[0] if r else x, L.y_of_step(b, step), "note")
                self.canvas.update()

    def _release_at(self, page, x, y):
        pr, self._press = self._press, None
        if not pr:
            return
        if pr["kind"] == "rubber":
            a = pr["a"]
            X, Y = self.canvas.to_screen(page, x, y)
            r = QRectF(QPointF(*a), QPointF(X, Y)).normalized()
            for eid, e in page.lay.elems.items():
                info = self.idmap.get(eid)
                if not info or e.kind != "note":
                    continue
                sx, sy = self.canvas.to_screen(page, e.x, e.y)
                if r.contains(sx, sy):
                    self.sel |= set(info.get("keys", []))
            self.rubber = None
            self._sync_ui()
            self.canvas.update()
            return
        if pr["kind"] == "drag" and pr["moved"]:
            self.canvas.ghost = None
            tg = self._target(page, x, y)
            base = pr["start"][0] if pr["start"] else None
            if tg and base:
                b, ti, st, t, pitch, step = tg
                key = base[0]
                dt = t - key[1]
                dp = 0 if self.song.tracks[key[0]].drum else pitch - key[2]
                if abs(dt) > 1e-6 or dp:
                    ks = [k for k, _ in pr["start"]]
                    self.sel = set(E.move(self.song, ks, dt, dp))
                    self.edited.emit("音符を動かす")
                    if dp:
                        self.preview.emit(key[0], key[2] + dp)
            self.canvas.update()

    # ================= キー操作 =================
    def key_pressed(self, e):
        k, mods = e.key(), e.modifiers()
        ctrl = bool(mods & Qt.ControlModifier)
        if k in (Qt.Key_Delete, Qt.Key_Backspace):
            self.apply("delete")
        elif k == Qt.Key_Up:
            self.apply("up12" if ctrl else "up")
        elif k == Qt.Key_Down:
            self.apply("down12" if ctrl else "down")
        elif k in (Qt.Key_Left, Qt.Key_Right):
            self._step_sel(-1 if k == Qt.Key_Left else 1)
        elif k == Qt.Key_Escape:
            self.sel = set()
            self._sync_ui()
            self.canvas.update()
        elif k == Qt.Key_Tab:
            self.apply("flip")
        elif k == Qt.Key_N:
            self.set_mode("input")
        elif k == Qt.Key_V and not ctrl:
            self.set_mode("select")
        elif k == Qt.Key_K:
            self.set_mode("chord")
        elif k == Qt.Key_R:
            self.set_mode("rest")
        elif k == Qt.Key_A and ctrl:
            self.sel = {kk for i in self.idmap.values() for kk in i.get("keys", [])}
            self._sync_ui()
            self.canvas.update()
        elif k == Qt.Key_C and ctrl:
            self.clip = E.copy(self.song, self.sel)
            self.status.emit(f"{len(self.clip.get('items', []))} 個の音符をコピーしました")
        elif k == Qt.Key_V and ctrl:
            self._paste()
        elif k == Qt.Key_Period:
            self.b_dot.setChecked(not self.b_dot.isChecked())
            self._flag("dot")
        elif k == Qt.Key_T:
            self.b_trip.setChecked(not self.b_trip.isChecked())
            self._flag("triplet")
        elif k in (Qt.Key_1, Qt.Key_2, Qt.Key_3, Qt.Key_4, Qt.Key_5, Qt.Key_6):
            self.set_base(["s", "e", "q", "h", "w", "t"][k - Qt.Key_1])
        else:
            return

    def _paste(self):
        if not self.clip.get("items"):
            return
        ti = None
        if self.sel:
            ti = min(k[0] for k in self.sel)
            t = max(n.end for _, n in E.resolve(self.song, self.sel))
        else:
            t = self.cursor_t
        ks = E.paste(self.song, self.clip, t, ti)
        self.sel = set(ks)
        self.edited.emit("貼り付け")

    def _step_sel(self, d: int):
        ks = sorted(self.sel, key=lambda k: (k[1], k[2]))
        if not ks:
            return
        ti = ks[0][0]
        allk = sorted({kk for i in self.idmap.values() if i["track"] == ti for kk in i.get("keys", [])},
                      key=lambda k: (k[1], k[2]))
        starts = sorted({k[1] for k in allk})
        cur = ks[-1][1] if d > 0 else ks[0][1]
        nxt = [s for s in starts if (s > cur + 1e-6 if d > 0 else s < cur - 1e-6)]
        if not nxt:
            return
        t = nxt[0] if d > 0 else nxt[-1]
        self.sel = {k for k in allk if abs(k[1] - t) < 1e-6}
        self._sync_ui()
        self.canvas.update()

    # ================= 編集の適用 =================
    def _apply_length(self):
        ks = E.set_length(self.song, self.sel, self.cur_len())
        self.sel = set(ks)
        self.edited.emit("長さを変える")

    def apply(self, op: str):
        if op in ("v1", "v2"):
            v = 1 if op == "v1" else 2
            if self.sel:
                self.sel = set(E.set_voice(self.song, self.sel, v))
                self.edited.emit("声部を変える")
            self.voice = v
            self._sync_ui()
            return
        if not self.sel:
            self.status.emit("先に音符を選んでください")
            return
        s = self.sel
        if op == "delete":
            E.delete(self.song, s)
            self.sel = set()
        elif op in ("up", "down"):
            self.sel = set(E.shift_pitch(self.song, s, 1 if op == "up" else -1))
        elif op in ("up12", "down12"):
            self.sel = set(E.shift_pitch(self.song, s, 12 if op == "up12" else -12))
        elif op in ("sharp", "flat", "natural"):
            self.sel = set(E.accidental(self.song, s, op))
        elif op == "flip":
            self.sel = set(E.flip_staff(self.song, s))
        else:
            return
        pr = E.resolve(self.song, self.sel)
        if pr and op not in ("delete", "flip") and not self.song.tracks[pr[0][0]].drum:
            self.preview.emit(pr[0][0], pr[0][1].pitch)
        self.edited.emit({"delete": "音符を消す", "flip": "上下の段を変える"}.get(op, "音の高さを変える"))

    def _clef_chosen(self, i):
        ti = self._cur_track()
        if ti is None:
            return
        self.song.tracks[ti].clef = self.clef_c.itemData(i)
        self.edited.emit("五線の種類を変える")

    def _cur_track(self):
        ti = getattr(self.main, "tracks", None) and self.main.tracks.current
        return ti if ti is not None and 0 <= ti < len(self.song.tracks) else None

    # ================= 画面の同期 =================
    def _sync_ui(self):
        pr = E.resolve(self.song, self.sel)
        if pr:
            vs = {n.voice for _, n in pr}
            self.b_v1.setChecked(vs == {1})
            self.b_v2.setChecked(vs == {2})
        else:
            self.b_v1.setChecked(self.voice == 1)
            self.b_v2.setChecked(self.voice == 2)
        ti = self._cur_track()
        if ti is not None:
            i = self.clef_c.findData(self.song.tracks[ti].clef or "auto")
            self.clef_c.blockSignals(True)
            self.clef_c.setCurrentIndex(max(0, i))
            self.clef_c.blockSignals(False)
        self._update_info()

    def sync_track(self):
        self._sync_ui()

    # ================= 再生位置 =================
    def set_playhead(self, beat: float):
        if not self.canvas.pages or self._stale:
            return
        bar = Fraction(self.song.bar_length).limit_denominator(48)
        for p in self.canvas.pages:
            lay = p.lay
            r = lay.x_at(beat, 0, self.idmap, bar)
            if r is None:
                continue
            x, m = r
            if lay.m0 <= m < lay.m0 + lay.nmeasures:
                bs = [b for b in lay.boxes if b.measure == m]
                if bs:
                    new = (p, x, min(b.top for b in bs) - 100, max(b.bottom for b in bs) + 100)
                    if new != self.canvas.playx:
                        self.canvas.playx = new
                        self.canvas.update()
                    return
