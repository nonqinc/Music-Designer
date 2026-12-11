"""楽器選択・設定・書き出しダイアログ。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem,
                               QPushButton, QLabel, QComboBox, QCheckBox, QLineEdit, QFileDialog,
                               QGroupBox, QFormLayout, QRadioButton, QButtonGroup, QDialogButtonBox,
                               QMessageBox)

from ..config import SAMPLE_RATES, Settings
from ..engine import audio
from ..engine.instruments import CATEGORIES, GM_JA, DRUM_KITS


class InstrumentDialog(QDialog):
    """カテゴリ → 楽器 の 2 段で選ぶ。選ぶとすぐ試し弾き。"""

    def __init__(self, program: int, drum: bool, preview=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("楽器を選ぶ")
        self.resize(560, 460)
        self.preview = preview
        self.program, self.drum = program, drum
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("左で種類、右で楽器を選んでください（選ぶと音が鳴ります）"))
        h = QHBoxLayout()
        self.cats = QListWidget()
        self.cats.setMaximumWidth(170)
        for name, _ in CATEGORIES:
            self.cats.addItem(name)
        self.cats.addItem("ドラムセット")
        self.insts = QListWidget()
        h.addWidget(self.cats)
        h.addWidget(self.insts, 1)
        lay.addLayout(h, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("決定")
        bb.button(QDialogButtonBox.Cancel).setText("やめる")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.cats.currentRowChanged.connect(self._fill)
        self.insts.currentItemChanged.connect(self._pick)
        self.insts.itemDoubleClicked.connect(lambda *_: self.accept())
        if drum:
            self.cats.setCurrentRow(len(CATEGORIES))
        else:
            for i, (_, r) in enumerate(CATEGORIES):
                if program in r:
                    self.cats.setCurrentRow(i)
        self._select_current()

    def _fill(self, row):
        self.insts.blockSignals(True)
        self.insts.clear()
        if row == len(CATEGORIES):
            for p, n in DRUM_KITS.items():
                it = QListWidgetItem(n)
                it.setData(Qt.UserRole, (p, True))
                self.insts.addItem(it)
        elif row >= 0:
            for p in CATEGORIES[row][1]:
                it = QListWidgetItem(GM_JA[p])
                it.setData(Qt.UserRole, (p, False))
                self.insts.addItem(it)
        self.insts.blockSignals(False)

    def _select_current(self):
        for i in range(self.insts.count()):
            if self.insts.item(i).data(Qt.UserRole) == (self.program, self.drum):
                self.insts.blockSignals(True)
                self.insts.setCurrentRow(i)
                self.insts.blockSignals(False)

    def _pick(self, it, _prev=None):
        if it is None:
            return
        self.program, self.drum = it.data(Qt.UserRole)
        if self.preview:
            self.preview(self.program, self.drum)


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, test_tone=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("設定")
        self.resize(560, 420)
        self.s = settings
        self.test_tone = test_tone
        lay = QVBoxLayout(self)

        g = QGroupBox("音の出力先")
        f = QFormLayout(g)
        self.dev = QComboBox()
        self.dev.addItem("既定のデバイス", None)
        self.devices = audio.list_output_devices()
        cur = 0
        for d in self.devices:
            self.dev.addItem(f"{d['name']}  [{d['api']}]", d)
            if d["name"] == settings.device_name and d["api"] == settings.device_api:
                cur = self.dev.count() - 1
        self.dev.setCurrentIndex(cur)
        f.addRow("デバイス", self.dev)
        self.sr = QComboBox()
        for r in SAMPLE_RATES:
            label = f"{r/1000:g} kHz" + ("（ハイレゾ）" if r > 48000 else "")
            self.sr.addItem(label, r)
        self.sr.setCurrentIndex(max(0, SAMPLE_RATES.index(settings.sample_rate)
                                    if settings.sample_rate in SAMPLE_RATES else 1))
        f.addRow("サンプリング周波数", self.sr)
        self.buf = QComboBox()
        for b in (128, 256, 512, 1024, 2048):
            self.buf.addItem(f"{b}（{'遅延小' if b <= 256 else '安定' if b >= 1024 else '標準'}）", b)
        self.buf.setCurrentIndex([128, 256, 512, 1024, 2048].index(settings.blocksize)
                                 if settings.blocksize in (128, 256, 512, 1024, 2048) else 2)
        f.addRow("バッファ", self.buf)
        self.exc = QCheckBox("WASAPI 排他モード（ハイレゾをそのまま出力）")
        self.exc.setChecked(settings.exclusive)
        f.addRow("", self.exc)
        row = QHBoxLayout()
        tb = QPushButton("🔊 テスト音")
        tb.clicked.connect(self._test)
        row.addWidget(tb)
        self.status = QLabel("")
        self.status.setObjectName("hint")
        row.addWidget(self.status, 1)
        f.addRow("", row)
        lay.addWidget(g)

        g2 = QGroupBox("音源（SoundFont .sf2）")
        h = QHBoxLayout(g2)
        self.sf = QLineEdit(settings.resolve_soundfont() or "")
        h.addWidget(self.sf, 1)
        b = QPushButton("選ぶ…")
        b.clicked.connect(self._pick_sf)
        h.addWidget(b)
        lay.addWidget(g2)
        hint = QLabel("より高品質な音にしたい場合は、市販・無料の SoundFont(.sf2) を選べます。\n"
                      "ASIO 対応機器は一覧に [ASIO] と表示されます。")
        hint.setObjectName("hint")
        lay.addWidget(hint)
        lay.addStretch(1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("保存")
        bb.button(QDialogButtonBox.Cancel).setText("やめる")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.dev.currentIndexChanged.connect(self._check)
        self.sr.currentIndexChanged.connect(self._check)
        self._check()

    def _dev_index(self):
        d = self.dev.currentData()
        return d["index"] if d else None

    def _check(self):
        ok = audio.check_rate(self._dev_index(), self.sr.currentData())
        self.status.setText("✔ このデバイスで使えます" if ok else
                            "⚠ このデバイスはこの周波数に未対応の可能性があります")

    def _pick_sf(self):
        p, _ = QFileDialog.getOpenFileName(self, "SoundFont を選ぶ", "", "SoundFont (*.sf2 *.sf3)")
        if p:
            self.sf.setText(p)

    def _test(self):
        self.apply()
        if self.test_tone:
            err = self.test_tone()
            if err:
                self.status.setText("✖ 出力できません: " + err[:80])

    def apply(self):
        d = self.dev.currentData()
        self.s.device_name = d["name"] if d else ""
        self.s.device_api = d["api"] if d else ""
        self.s.sample_rate = self.sr.currentData()
        self.s.blocksize = self.buf.currentData()
        self.s.exclusive = self.exc.isChecked()
        self.s.soundfont = self.sf.text().strip()

    def accept(self):
        self.apply()
        super().accept()


class ExportDialog(QDialog):
    FORMATS = [("wav", "WAV（高音質・ハイレゾ可）"), ("mp3", "MP3（320kbps）"),
               ("stems", "楽器ごとの WAV（まとめて）"), ("mid", "MIDI"), ("xml", "楽譜（MusicXML）")]

    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("書き出し")
        self.s = settings
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("書き出す形式を選んでください"))
        self.grp = QButtonGroup(self)
        for i, (k, label) in enumerate(self.FORMATS):
            rb = QRadioButton(label)
            rb.setProperty("key", k)
            self.grp.addButton(rb, i)
            lay.addWidget(rb)
        self.grp.button(0).setChecked(True)
        f = QFormLayout()
        self.sr = QComboBox()
        for r in SAMPLE_RATES:
            self.sr.addItem(f"{r/1000:g} kHz", r)
        self.sr.setCurrentIndex(SAMPLE_RATES.index(settings.sample_rate)
                                if settings.sample_rate in SAMPLE_RATES else 1)
        f.addRow("サンプリング周波数", self.sr)
        self.depth = QComboBox()
        for d in ("16bit", "24bit", "32bit float"):
            self.depth.addItem(d)
        self.depth.setCurrentText(settings.wav_depth)
        f.addRow("ビット深度（WAV）", self.depth)
        lay.addLayout(f)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("書き出す…")
        bb.button(QDialogButtonBox.Cancel).setText("やめる")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.grp.idToggled.connect(self._upd)
        self._upd()

    def _upd(self, *a):
        k = self.kind
        self.sr.setEnabled(k in ("wav", "mp3", "stems"))
        self.depth.setEnabled(k in ("wav", "stems"))

    @property
    def kind(self) -> str:
        return self.grp.checkedButton().property("key")

    def values(self):
        self.s.wav_depth = self.depth.currentText()
        return self.kind, self.sr.currentData(), self.depth.currentText()
