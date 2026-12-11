"""鼻歌・マイク・音声ファイル・MIDIキーボードから音符を作るダイアログ。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QPushButton,
                               QProgressBar, QFileDialog, QCheckBox, QDialogButtonBox, QFormLayout)

from ..engine import transcribe as T, midiin
from ..engine.model import Note
from . import workers

SRC_MIC, SRC_FILE, SRC_MIDI = 0, 1, 2


class RecordDialog(QDialog):
    def __init__(self, main, parent=None):
        super().__init__(parent or main)
        self.main = main
        self.setWindowTitle("鼻歌・演奏から楽譜を作る")
        self.resize(480, 360)
        self.notes: list[Note] = []
        self.tempo = int(main.song.tempo)
        self.set_tempo = False
        self.rec: T.Recorder | None = None
        self.midi_events: list[tuple[bool, int, int, float]] = []
        self.midi_on = False
        self.t_start = 0.0
        self.audio = None
        self.busy = False

        lay = QVBoxLayout(self)
        f = QFormLayout()
        self.src = QComboBox()
        self.src.addItems(["🎤 マイクで録音（鼻歌・歌・楽器）", "📂 音声ファイルを読み込む", "🎹 MIDIキーボードで弾く"])
        self.mode = QComboBox()
        self.mode.addItems(["単音のメロディ（鼻歌・歌・単音の楽器）", "ピアノ・和音（実験的）"])
        self.grid = QComboBox()
        self.grid.addItems(["ざっくり（8分音符まで）", "細かく（16分音符まで）"])
        self.dev = QComboBox()
        self.auto_tempo = QCheckBox("テンポを自動で合わせる（オフなら曲のテンポ）")
        f.addRow("入力", self.src)
        f.addRow("種類", self.mode)
        f.addRow("細かさ", self.grid)
        f.addRow("デバイス", self.dev)
        f.addRow("", self.auto_tempo)
        lay.addLayout(f)

        self.btn = QPushButton("● 録音開始")
        self.btn.setMinimumHeight(44)
        self.btn.clicked.connect(self.toggle)
        lay.addWidget(self.btn)
        self.level = QProgressBar()
        self.level.setRange(0, 100)
        self.level.setTextVisible(False)
        lay.addWidget(self.level)
        self.msg = QLabel("「録音開始」を押して歌う／弾く → 「停止」で楽譜になります。")
        self.msg.setWordWrap(True)
        self.msg.setObjectName("hint")
        lay.addWidget(self.msg, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = bb.button(QDialogButtonBox.Ok)
        self.ok.setText("新しい楽器として追加")
        self.ok.setEnabled(False)
        bb.button(QDialogButtonBox.Cancel).setText("やめる")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

        self.src.currentIndexChanged.connect(self._src_changed)
        self.dev.currentIndexChanged.connect(self._dev_changed)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        main.midi.note.connect(self._midi_note)
        self._src_changed()

    # ---- 入力切替 ----
    def _src_changed(self):
        s = self.src.currentIndex()
        self.dev.blockSignals(True)
        self.dev.clear()
        if s == SRC_MIC:
            self.dev.addItem("（既定のマイク）", None)
            for d in T.list_input_devices():
                self.dev.addItem(f"{d['name']}  [{d['api']}]", d["index"])
            self.btn.setText("● 録音開始")
        elif s == SRC_MIDI:
            names = midiin.list_inputs()
            if not names:
                self.dev.addItem("（MIDIキーボードが見つかりません）", "")
            for n in names:
                self.dev.addItem(n, n)
            cur = self.main.settings.midi_in
            i = self.dev.findData(cur)
            if i >= 0:
                self.dev.setCurrentIndex(i)
            self.btn.setText("● 録音開始（弾きはじめた所から）")
        else:
            self.dev.addItem("—", None)
            self.btn.setText("📂 ファイルを選ぶ")
        self.dev.setEnabled(s != SRC_FILE)
        self.dev.blockSignals(False)
        self.mode.setEnabled(s != SRC_MIDI)
        self.grid.setEnabled(True)
        self.auto_tempo.setEnabled(s != SRC_MIDI)
        if s == SRC_MIDI:
            self._dev_changed()

    def _dev_changed(self):
        if self.src.currentIndex() == SRC_MIDI:
            name = self.dev.currentData() or ""
            if name:
                err = self.main.open_midi(name)
                if err:
                    self.msg.setText(f"⚠ MIDIキーボードを開けません: {err}")

    # ---- 録音 ----
    def toggle(self):
        if self.busy:
            return
        s = self.src.currentIndex()
        if s == SRC_FILE:
            p, _ = QFileDialog.getOpenFileName(self, "音声ファイルを選ぶ", self.main.settings.last_dir,
                                               "音声 (*.wav *.flac *.ogg *.mp3 *.aiff);;すべて (*)")
            if p:
                self._analyze_file(p)
            return
        recording = self.rec is not None or self.midi_on
        if not recording:
            self.notes = []
            self.ok.setEnabled(False)
            if s == SRC_MIC:
                self.rec = T.Recorder(self.dev.currentData())
                self.rec.start()
                if self.rec.error:
                    self.msg.setText(f"⚠ マイクを開けません: {self.rec.error}")
                    self.rec = None
                    return
            else:
                self.midi_events = []
                self.midi_on = True
                self.t_start = 0.0
            self.btn.setText("■ 停止して楽譜にする")
            self.msg.setText("録音中…")
            self.timer.start(60)
        else:
            self.timer.stop()
            self.btn.setText("● 録音開始" if s == SRC_MIC else "● 録音開始（弾きはじめた所から）")
            if s == SRC_MIC and self.rec:
                x, sr = self.rec.stop()
                self.rec = None
                self._analyze(x, sr)
            else:
                self.midi_on = False
                self._finish_midi()

    def _tick(self):
        if self.rec:
            self.level.setValue(int(min(1.0, self.rec.level * 3) * 100))
            self.msg.setText(f"録音中… {self.rec.seconds:.1f} 秒")
        elif self.midi_on:
            n = sum(1 for e in self.midi_events if e[0])
            self.msg.setText(f"録音中… {n} 音")

    def _midi_note(self, on, pitch, vel, t):
        if not self.midi_on:
            return
        if not self.midi_events and not on:
            return
        if not self.midi_events:
            self.t_start = t
        self.midi_events.append((on, pitch, vel, t))

    def _finish_midi(self):
        bpm = float(self.main.song.tempo)
        grid = 0.5 if self.grid.currentIndex() == 0 else 0.25
        b = bpm / 60.0
        open_: dict[int, tuple[float, int]] = {}
        raw = []
        for on, p, v, t in self.midi_events:
            if on:
                open_[p] = (t - self.t_start, v)
            elif p in open_:
                s, vel = open_.pop(p)
                raw.append((s, max(0.05, t - self.t_start - s), p, vel))
        end = (self.midi_events[-1][3] - self.t_start) if self.midi_events else 0
        for p, (s, vel) in open_.items():
            raw.append((s, max(0.1, end - s), p, vel))
        notes = []
        for s, l, p, v in raw:
            notes.append(Note(round(s * b / grid) * grid, max(grid, round(l * b / grid) * grid), p, v))
        notes.sort(key=lambda n: (n.start, n.pitch))
        self._done(notes, int(bpm), False)

    # ---- 解析 ----
    def _analyze_file(self, path):
        self.busy = True
        self.msg.setText("読み込んで解析中…")
        self.main.settings.last_dir = str(__import__("pathlib").Path(path).parent)

        def job():
            x, sr = T.load_audio(path)
            return self._run(x, sr)

        workers.start(self, job, on_done=self._worker_done, on_fail=self._fail)

    def _analyze(self, x, sr):
        self.busy = True
        self.msg.setText("解析中…")
        workers.start(self, lambda: self._run(x, sr), on_done=self._worker_done, on_fail=self._fail)

    def _run(self, x, sr):
        mode = "mono" if self.mode.currentIndex() == 0 else "poly"
        grid = 0.5 if self.grid.currentIndex() == 0 else 0.25
        auto = self.auto_tempo.isChecked()
        return T.analyze(x, sr, mode, None if auto else self.main.song.tempo, grid) + (auto,)

    def _worker_done(self, r):
        notes, bpm, auto = r
        self.busy = False
        self._done(notes, bpm, auto)

    def _fail(self, m):
        self.busy = False
        self.msg.setText(f"⚠ 解析できませんでした: {m}")

    def _done(self, notes, bpm, auto):
        self.notes, self.tempo, self.set_tempo = notes, int(bpm), auto
        if not notes:
            self.msg.setText("音が見つかりませんでした。もう少し大きな声／音で、はっきり録ってみてください。")
            self.ok.setEnabled(False)
            return
        beats = max(n.start + n.length for n in notes)
        self.msg.setText(f"{len(notes)} 個の音を見つけました（約 {beats:.0f} 拍、テンポ {bpm}）。"
                         "「新しい楽器として追加」を押すと楽譜に入ります。後から直せます。")
        self.ok.setEnabled(True)

    def done(self, r):
        self.timer.stop()
        if self.rec:
            self.rec.stop()
            self.rec = None
        self.midi_on = False
        try:
            self.main.midi.note.disconnect(self._midi_note)
        except Exception:
            pass
        super().done(r)
