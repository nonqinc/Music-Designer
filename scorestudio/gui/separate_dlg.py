"""音楽ファイルを楽器別に分けて楽譜にするダイアログ。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QCheckBox,
                               QComboBox, QProgressBar, QFileDialog, QDialogButtonBox, QFormLayout)

from ..engine import separate as S
from . import workers


class SeparateDialog(QDialog):
    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.setWindowTitle("音楽ファイルを楽器別に分けて楽譜にする")
        self.resize(500, 420)
        self.tracks = []
        self.tempo = int(main.song.tempo)
        self.set_tempo = False
        self.path = ""
        self.worker = None
        lay = QVBoxLayout(self)
        self.file_b = QPushButton("📂 音楽ファイルを選ぶ（wav / mp3 / flac）")
        self.file_b.setMinimumHeight(40)
        self.file_b.clicked.connect(self.pick)
        lay.addWidget(self.file_b)
        self.model_l = QLabel()
        self.model_l.setWordWrap(True)
        lay.addWidget(self.model_l)
        self.dl_b = QPushButton(f"分離モデルをダウンロード（約{S.MODEL_MB}MB・初回のみ）")
        self.dl_b.clicked.connect(self.download)
        lay.addWidget(self.dl_b)
        f = QFormLayout()
        self.cb = {}
        row = QHBoxLayout()
        for k in ("vocals", "guitar", "piano", "bass", "other", "drums"):
            c = QCheckBox(S.STEM_JA[k])
            c.setChecked(True)
            self.cb[k] = c
            row.addWidget(c)
        f.addRow("楽譜にするパート", row)
        self.guess = QCheckBox("音色を聞き分けて、近い楽器の音にする（エレキギター・ストリングス・フルートなど）")
        self.guess.setChecked(True)
        f.addRow("", self.guess)
        self.grid = QComboBox()
        self.grid.addItems(["ざっくり（8分音符まで）", "細かく（16分音符まで）"])
        f.addRow("細かさ", self.grid)
        self.auto = QCheckBox("テンポを自動で合わせる（オフなら曲のテンポ）")
        self.auto.setChecked(True)
        f.addRow("", self.auto)
        lay.addLayout(f)
        self.run_b = QPushButton("▶ 分けて楽譜にする")
        self.run_b.setMinimumHeight(40)
        self.run_b.clicked.connect(self.start)
        lay.addWidget(self.run_b)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        lay.addWidget(self.bar)
        self.msg = QLabel("パソコンの性能により、1曲で数分かかります。結果は完璧ではないので、後から手直ししてください。")
        self.msg.setWordWrap(True)
        self.msg.setObjectName("hint")
        lay.addWidget(self.msg, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = bb.button(QDialogButtonBox.Ok)
        self.ok.setText("楽器として追加")
        self.ok.setEnabled(False)
        bb.button(QDialogButtonBox.Cancel).setText("やめる")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._refresh()

    def _refresh(self):
        has, new = S.has_model(), S.has_new_model()
        if new:
            self.model_l.setText("✅ 分離モデル：準備できています（6パート：ボーカル・ギター・ピアノ・ベース・その他・ドラム）")
        elif has:
            self.model_l.setText("✅ 4パート版のモデルがあります。ギター・ピアノも分けるには新しいモデルを入れてください")
            self.dl_b.setText(f"ギター・ピアノも分けられるモデルを入れる（約{S.MODEL_MB}MB）")
        else:
            self.model_l.setText("分離モデルがまだありません（初回だけダウンロードが必要です）")
        self.dl_b.setVisible(not new)
        for k in ("guitar", "piano"):
            self.cb[k].setEnabled(new)
        self.run_b.setEnabled(bool(self.path) and has and not self.worker)

    def pick(self):
        p, _ = QFileDialog.getOpenFileName(self, "音楽ファイルを選ぶ", self.main.settings.last_dir,
                                           "音声 (*.wav *.mp3 *.flac *.ogg *.aiff);;すべて (*)")
        if p:
            self.path = p
            self.file_b.setText("📂 " + Path(p).name)
            self.main.settings.last_dir = str(Path(p).parent)
            self._refresh()

    def _busy(self, on: bool):
        self.worker = None if not on else self.worker
        for w in (self.file_b, self.dl_b, self.run_b):
            w.setEnabled(not on)
        if not on:
            self._refresh()

    def download(self):
        self._busy(True)
        self.msg.setText("ダウンロード中…（回線によっては数分かかります）")
        self.worker = workers.start(self, S.download_model, on_done=self._dl_done, on_fail=self._fail,
                                    on_progress=lambda f: self.bar.setValue(int(f * 100)))

    def _dl_done(self, _):
        self.msg.setText("ダウンロードできました。ファイルを選んで「分けて楽譜にする」を押してください。")
        self.bar.setValue(0)
        self._busy(False)

    def start(self):
        which = [k for k, c in self.cb.items() if c.isChecked()]
        if not which:
            self.msg.setText("楽譜にするパートを1つ以上選んでください。")
            return
        grid = 0.5 if self.grid.currentIndex() == 0 else 0.25
        tempo = None if self.auto.isChecked() else self.main.song.tempo
        self.set_tempo = self.auto.isChecked()
        self._busy(True)
        self.msg.setText("分離して解析しています…")
        path = self.path

        sf2 = self.main.sf2 if self.guess.isChecked() else None

        def job(progress=None, cancel=None):
            return S.run(path, which, tempo, grid, progress, cancel, sf2=sf2)

        self.worker = workers.start(self, job, on_done=self._done, on_fail=self._fail,
                                    on_progress=lambda f: self.bar.setValue(int(f * 100)))

    def _done(self, r):
        tracks, bpm = r
        self.tracks, self.tempo = tracks, bpm
        self.bar.setValue(100)
        self._busy(False)
        if not tracks:
            self.msg.setText("音符を見つけられませんでした。")
            return
        self.msg.setText("できました： " + "、".join(f"{t.name}（{len(t.notes)}音）" for t in tracks)
                         + f"　テンポ {bpm}。「楽器として追加」を押してください。")
        self.ok.setEnabled(True)

    def _fail(self, m):
        self._busy(False)
        self.bar.setValue(0)
        if m:
            self.msg.setText("⚠ " + m)

    def done(self, r):
        if self.worker:
            self.worker.cancel.set()
        super().done(r)
