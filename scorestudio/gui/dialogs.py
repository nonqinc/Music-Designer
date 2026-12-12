"""楽器選択・設定・書き出しダイアログ。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem,
                               QPushButton, QLabel, QComboBox, QCheckBox, QLineEdit, QFileDialog,
                               QGroupBox, QFormLayout, QRadioButton, QButtonGroup, QDialogButtonBox,
                               QMessageBox)

from PySide6.QtWidgets import QPlainTextEdit

from ..config import SAMPLE_RATES, Settings
from ..engine import audio, voicevox
from . import workers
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
        self.cats.addItem("🎤 歌声（VOICEVOX）")
        self.is_voice = False
        self.voice: tuple[int, str] | None = None
        self.insts = QListWidget()
        h.addWidget(self.cats)
        h.addWidget(self.insts, 1)
        lay.addLayout(h, 1)
        self.vmsg = QLabel("")
        self.vmsg.setWordWrap(True)
        self.vmsg.setOpenExternalLinks(True)
        self.vmsg.setObjectName("hint")
        lay.addWidget(self.vmsg)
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
        self.vmsg.setText("")
        if row == len(CATEGORIES) + 1:
            self.insts.blockSignals(False)
            self._load_voices()
            return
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
            if self.insts.item(i).data(Qt.UserRole) == (self.program, self.drum) and not self.is_voice:
                self.insts.blockSignals(True)
                self.insts.setCurrentRow(i)
                self.insts.blockSignals(False)

    def _load_voices(self):
        it = QListWidgetItem("VOICEVOX に接続中…（初回は起動に十数秒かかります）")
        it.setFlags(Qt.NoItemFlags)
        self.insts.addItem(it)

        def job(progress=None, cancel=None):
            voicevox.service.ensure_running(progress=progress, cancel=cancel)
            return voicevox.service.voices()

        def done(voices):
            if self.cats.currentRow() != len(CATEGORIES) + 1:
                return
            self.insts.clear()
            if not voices:
                self.vmsg.setText("歌える声が見つかりませんでした。VOICEVOX を最新版にしてください。")
            for v in voices:
                li = QListWidgetItem(v["label"])
                li.setData(Qt.UserRole, ("voice", v["id"], v["label"]))
                self.insts.addItem(li)

        def fail(msg):
            if self.cats.currentRow() != len(CATEGORIES) + 1:
                return
            self.insts.clear()
            link = f'<a href="{voicevox.DOWNLOAD_URL}" style="color:#7FB0FF;">VOICEVOX をダウンロード（無料）</a>'
            self.vmsg.setText("⚠ " + (msg or "接続できませんでした").replace("\n", "<br>") + "<br>" + link)

        self._vw = workers.start(self, job, on_done=done, on_fail=fail)

    def _pick(self, it, _prev=None):
        if it is None:
            return
        d = it.data(Qt.UserRole)
        if d and d[0] == "voice":
            self.is_voice, self.voice = True, (d[1], d[2])
            return
        self.is_voice, self.voice = False, None
        self.program, self.drum = d
        if self.preview:
            self.preview(self.program, self.drum)


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, test_tone=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("設定")
        self.resize(600, 560)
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
        g3 = QGroupBox("歌声（VOICEVOX）")
        f3 = QFormLayout(g3)
        self.vv_url = QLineEdit(settings.voicevox_url)
        f3.addRow("接続先", self.vv_url)
        row3 = QHBoxLayout()
        self.vv_exe = QLineEdit(settings.voicevox_exe)
        self.vv_exe.setPlaceholderText("空欄なら自動で探します（vv-engine の run.exe）")
        row3.addWidget(self.vv_exe, 1)
        bx = QPushButton("選ぶ…")
        bx.clicked.connect(self._pick_vv)
        row3.addWidget(bx)
        f3.addRow("エンジン", row3)
        row4 = QHBoxLayout()
        bt = QPushButton("接続テスト")
        bt.clicked.connect(self._test_vv)
        row4.addWidget(bt)
        self.vv_stat = QLabel("")
        self.vv_stat.setObjectName("hint")
        self.vv_stat.setWordWrap(True)
        row4.addWidget(self.vv_stat, 1)
        f3.addRow("", row4)
        lay.addWidget(g3)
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

    def _pick_vv(self):
        p, _ = QFileDialog.getOpenFileName(self, "VOICEVOX エンジンを選ぶ", "", "run.exe (run.exe);;すべて (*.*)")
        if p:
            self.vv_exe.setText(p)

    def _test_vv(self):
        voicevox.service.configure(self.vv_url.text().strip(), self.vv_exe.text().strip(), self.s.voicevox_teacher)
        self.vv_stat.setText("接続中…（起動していなければ自動で起動します）")

        def job(progress=None, cancel=None):
            voicevox.service.ensure_running(progress=progress, cancel=cancel)
            return len(voicevox.service.voices())

        workers.start(self, job,
                      on_done=lambda n: self.vv_stat.setText(f"✔ 接続できました（歌える声: {n}種類）"),
                      on_fail=lambda m: self.vv_stat.setText("✖ " + (m or "").split("\n")[0][:120]))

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
        self.s.voicevox_url = self.vv_url.text().strip() or voicevox.DEFAULT_URL
        self.s.voicevox_exe = self.vv_exe.text().strip()

    def accept(self):
        self.apply()
        super().accept()


class ExportDialog(QDialog):
    FORMATS = [("wav", "WAV（高音質・ハイレゾ可）"), ("mp3", "MP3（320kbps）"),
               ("stems", "楽器ごとの WAV（まとめて）"), ("stems_mp3", "楽器ごとの MP3（まとめて）"),
               ("mid", "MIDI"), ("stems_mid", "楽器ごとの MIDI（まとめて）"),
               ("xml", "楽譜（MusicXML）"), ("pdf", "楽譜（PDF・A4）")]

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
        self.sr.setEnabled(k in ("wav", "mp3", "stems", "stems_mp3"))
        self.depth.setEnabled(k in ("wav", "stems"))

    @property
    def kind(self) -> str:
        return self.grp.checkedButton().property("key")

    def values(self):
        self.s.wav_depth = self.depth.currentText()
        return self.kind, self.sr.currentData(), self.depth.currentText()


class LyricsDialog(QDialog):
    def __init__(self, track, parent=None):
        super().__init__(parent)
        self.t = track
        self.setWindowTitle(f"歌詞：{track.name}")
        self.resize(560, 420)
        lay = QVBoxLayout(self)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        lay.addWidget(self.info)
        self.edit = QPlainTextEdit()
        self.edit.setPlaceholderText("ここに歌詞を入れてください（漢字もOK）\n例：きらきらひかる おそらのほしよ")
        self.edit.setPlainText(voicevox.track_lyrics_text(track))
        lay.addWidget(self.edit, 1)
        self.moras = QLabel("")
        self.moras.setWordWrap(True)
        self.moras.setObjectName("hint")
        lay.addWidget(self.moras)
        tip = QLabel("・歌詞は音符に1音ずつ順番に割り当てられます（「きゃ」「しゅ」は1音）\n"
                     "・読み方を変えたいときはひらがなで書いてください（例：「こんにちは」→「こんにちわ」）\n"
                     "・歌詞が空の音符は「ラ」で歌います")
        tip.setObjectName("hint")
        lay.addWidget(tip)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("音符に割り当てる")
        bb.button(QDialogButtonBox.Cancel).setText("やめる")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.edit.textChanged.connect(self._upd)
        self._upd()

    def _upd(self):
        n = len(voicevox.melody_notes(self.t))
        m = voicevox.split_moras(self.edit.toPlainText())
        self.info.setText(f"このトラックの音符: <b>{n}</b> 個　／　歌詞の音数: <b>{len(m)}</b>")
        shown = "・".join(m[:40]) + (" …" if len(m) > 40 else "")
        warn = ""
        if len(m) > n:
            warn = f"\n⚠ 音符が {len(m) - n} 個足りません（余った歌詞は使われません）"
        elif m and len(m) < n:
            warn = f"\n（残りの {n - len(m)} 個の音符は「ラ」で歌います）"
        self.moras.setText("読み：" + (shown or "（まだありません）") + warn)

    def text(self) -> str:
        return self.edit.toPlainText()
