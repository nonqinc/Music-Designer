"""メインウィンドウ。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence, QUndoStack, QUndoCommand, QActionGroup
from PySide6.QtWidgets import (QDockWidget, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QSplitter, QTabWidget,
                               QToolBar, QLabel, QDoubleSpinBox, QComboBox, QPushButton, QFileDialog,
                               QMessageBox, QProgressDialog, QApplication, QSizePolicy, QInputDialog)

from ..config import APP_TITLE, VERSION, Settings
from ..engine import midiin
from ..engine import audio
from ..engine.model import Song, Track, Note, demo_song
from ..engine.render import render_song
from ..engine import export as ex
from . import workers
from .dialogs import InstrumentDialog, SettingsDialog, ExportDialog, LyricsDialog
from ..engine import voicevox
from .aipanel import AiPanel, AiSettingsDialog
from .keyboard import Keyboard
from .pianoroll import PianoRollPanel
from .scoreedit import ScoreEditor
from .tracks import TrackPanel

NOTE_LENGTHS = [("𝅝 全", 4.0), ("𝅗𝅥 2分", 2.0), ("♩ 4分", 1.0), ("♪ 8分", 0.5), ("𝅘𝅥𝅯 16分", 0.25)]
KEYS = [(0, "ハ長調 / イ短調"), (1, "ト長調 (♯1)"), (2, "ニ長調 (♯2)"), (3, "イ長調 (♯3)"),
        (4, "ホ長調 (♯4)"), (5, "ロ長調 (♯5)"), (-1, "ヘ長調 (♭1)"), (-2, "変ロ長調 (♭2)"),
        (-3, "変ホ長調 (♭3)"), (-4, "変イ長調 (♭4)"), (-5, "変ニ長調 (♭5)")]
TIME_SIGS = ["4/4", "3/4", "2/4", "6/8", "5/4", "12/8"]
FILE_FILTER = "Music Designer 曲ファイル (*.mdsong);;MIDI (*.mid *.midi);;すべて (*.*)"


class SnapCmd(QUndoCommand):
    def __init__(self, win, before: dict, after: dict, text: str):
        super().__init__(text)
        self.win, self.before, self.after = win, before, after
        self.first = True

    def redo(self):
        if self.first:
            self.first = False
            return
        self.win.restore(self.after)

    def undo(self):
        self.win.restore(self.before)


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings | None = None, song: Song | None = None):
        super().__init__()
        self.settings = settings or Settings.load()
        self.song = song or demo_song()
        self.path: Path | None = None
        self.dirty = False
        self.undo = QUndoStack(self)
        self._snap = self.song.to_dict()
        self._cache_key = None
        self._cache_buf = None
        self._rendering = None
        self._play_after_render = False
        self.engine: audio.AudioEngine | None = None
        self._step_chord_start = None
        self.sf2 = self.settings.resolve_soundfont()
        self._configure_voicevox()

        self.setWindowTitle(APP_TITLE)
        self.resize(1360, 860)
        self._build_ui()
        self._build_menu()
        self.load_song(self.song)
        self._warm_up()
        self.midi = midiin.MidiIn(self)
        self.midi.note.connect(self._midi_live)
        if self.settings.midi_in:
            self.midi.open(self.settings.midi_in)
        self.start_audio()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(30)
        self.relive = QTimer(self)
        self.relive.setSingleShot(True)
        self.relive.timeout.connect(self._restart_if_playing)
        self.setAcceptDrops(True)

    # ================= UI =================
    def _build_ui(self):
        tb = QToolBar("メイン")
        tb.setMovable(False)
        self.addToolBar(tb)

        def btn(text, tip, slot, name=None, checkable=False):
            b = QPushButton(text)
            b.setToolTip(tip)
            if name:
                b.setObjectName(name)
            b.setCheckable(checkable)
            b.clicked.connect(slot)
            tb.addWidget(b)
            return b

        btn("📄 新規", "新しい曲", self.new_song)
        btn("📂 開く", "曲ファイル／MIDI を開く", self.open_file)
        btn("💾 保存", "保存 (Ctrl+S)", self.save)
        tb.addSeparator()
        btn("⏮", "最初に戻る", self.rewind)
        self.play_b = btn("▶ 再生", "再生（スペースキー）", self.toggle_play, "play")
        self.stop_b = btn("■ 停止", "停止", self.stop, "stop")
        tb.addSeparator()
        tb.addWidget(QLabel(" テンポ "))
        self.tempo = QDoubleSpinBox()
        self.tempo.setRange(20, 300)
        self.tempo.setDecimals(0)
        self.tempo.setSuffix(" BPM")
        self.tempo.editingFinished.connect(self._tempo)
        tb.addWidget(self.tempo)
        tb.addWidget(QLabel(" 拍子 "))
        self.ts = QComboBox()
        self.ts.addItems(TIME_SIGS)
        self.ts.currentTextChanged.connect(self._timesig)
        tb.addWidget(self.ts)
        tb.addWidget(QLabel(" 調 "))
        self.key = QComboBox()
        for k, n in KEYS:
            self.key.addItem(n, k)
        self.key.currentIndexChanged.connect(self._key)
        tb.addWidget(self.key)
        tb.addSeparator()
        self.export_b = btn("📤 書き出し", "WAV / MP3 / MIDI / 楽譜 に書き出す", self.export)
        self.print_b = btn("🖨 印刷", "楽譜・パート譜・コード譜を印刷／PDFに保存（Ctrl+P）", self.print_dialog)
        self.settings_b = btn("⚙ 設定", "出力デバイス・音質・音源", self.open_settings)
        self.ai_b = btn("🤖 AI", "AI作曲アシスタントを表示／非表示", self._toggle_ai, checkable=True)
        self.guide_b = btn("❓ ガイド", "使い方ガイド（知りたいことを選ぶと、画面を光らせて説明します）", self.tutorial)
        self.toolbar = tb

        # 中央
        central = QWidget()
        cl = QVBoxLayout(central)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        split = QSplitter(Qt.Horizontal)
        self.tracks = TrackPanel()
        self.tracks.selected.connect(self.select_track)
        self.tracks.edited.connect(self.commit)
        self.tracks.live_changed.connect(self._live_changed)
        self.tracks.pick_instrument.connect(self.pick_instrument)
        self.tracks.delete.connect(self.delete_track)
        self.tracks.edit_lyrics.connect(self.edit_lyrics)
        self.tracks.add.connect(self.add_track)
        split.addWidget(self.tracks)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        # 入力バー
        ib = QHBoxLayout()
        ib.setContentsMargins(8, 6, 8, 6)
        ib.addWidget(QLabel("音符の長さ:"))
        self.len_group = QActionGroup(self)
        self.len_btns = []
        for label, ln in NOTE_LENGTHS:
            b = QPushButton(label)
            b.setCheckable(True)
            b.setToolTip(f"新しく置く音符の長さ（{ln} 拍）")
            b.clicked.connect(lambda _=False, v=ln: self.set_note_len(v))
            ib.addWidget(b)
            self.len_btns.append((b, ln))
        self.dot = QPushButton("付点")
        self.dot.setCheckable(True)
        self.dot.setToolTip("長さを 1.5 倍にする")
        self.dot.toggled.connect(lambda *_: self._apply_len())
        ib.addWidget(self.dot)
        ib.addSpacing(16)
        self.step_b = QPushButton("⌨ 鍵盤で入力")
        self.step_b.setCheckable(True)
        self.step_b.setToolTip("ONにすると、下の鍵盤やPCキー(A〜L)を押した音が\n緑の線の位置に順番に書き込まれます")
        self.step_b.toggled.connect(self._step_mode)
        ib.addWidget(self.step_b)
        ib.addStretch(1)
        self.hint = QLabel("クリック＝音符を置く ／ ドラッグ＝移動・長さ ／ 右クリック＝消す ／ Ctrl+ホイール＝拡大")
        self.hint.setObjectName("hint")
        ib.addWidget(self.hint)
        self.input_bar = QWidget()
        self.input_bar.setLayout(ib)
        rl.addWidget(self.input_bar)

        self.tabs = QTabWidget()
        self.roll_panel = PianoRollPanel()
        self.roll = self.roll_panel.roll
        self.roll.changed.connect(self.commit)
        self.roll.seek.connect(self.seek)
        self.roll.preview_on.connect(lambda p: self._live_on(p, 100))
        self.roll.preview_off.connect(self._live_off)
        self.tabs.addTab(self.roll_panel, "🎹 かんたん入力（ピアノロール）")
        self.score = ScoreEditor(self)
        self.score.edited.connect(self._score_edited)
        self.score.preview.connect(self._score_preview)
        self.score.status.connect(lambda m: self.statusBar().showMessage(m, 4000))
        self.score.track_picked.connect(self._score_track)
        self.tabs.addTab(self.score, "🎼 五線譜（見る・直す）")
        self.tabs.currentChanged.connect(self._tab)
        rl.addWidget(self.tabs, 1)

        kb = QHBoxLayout()
        kb.setContentsMargins(8, 4, 8, 6)
        down = QPushButton("◀ 低く")
        up = QPushButton("高く ▶")
        down.clicked.connect(lambda: self._octave(-1))
        up.clicked.connect(lambda: self._octave(1))
        self.kbd = Keyboard()
        self.kbd.note_on.connect(self._kbd_on)
        self.kbd.note_off.connect(self._kbd_off)
        kb.addWidget(down)
        kb.addWidget(self.kbd, 1)
        kb.addWidget(up)
        rl.addLayout(kb)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        cl.addWidget(split)
        self.setCentralWidget(central)

        self.ai_panel = AiPanel(self.settings, lambda: (self.song, self.roll.track), self.apply_ai_actions)
        self.ai_panel.undo_fn = self.undo.undo
        self.ai_panel.open_settings.connect(self.open_ai_settings)
        self.ai_dock = QDockWidget("AI", self)
        self.ai_dock.setObjectName("aiDock")
        self.ai_dock.setWidget(self.ai_panel)
        self.ai_dock.setFeatures(QDockWidget.DockWidgetClosable | QDockWidget.DockWidgetMovable)
        self.ai_dock.setTitleBarWidget(QWidget())
        self.ai_dock.setMinimumWidth(330)
        self.addDockWidget(Qt.RightDockWidgetArea, self.ai_dock)
        self.ai_dock.visibilityChanged.connect(lambda v: self.ai_b.setChecked(v))
        self.ai_dock.setVisible(self.settings.ai_panel)
        self.ai_b.setChecked(self.settings.ai_panel)

        self.pos_l = QLabel()
        self.statusBar().addPermanentWidget(self.pos_l)
        self.audio_l = QLabel()
        self.statusBar().addPermanentWidget(self.audio_l)
        self.set_note_len(1.0)
        self.kbd.set_octave(self.settings.octave)

    def _build_menu(self):
        mb = self.menuBar()
        m = mb.addMenu("ファイル")
        self.menus = {"file": m}
        self._act(m, "新規", self.new_song, QKeySequence.New)
        self._act(m, "開く…", self.open_file, QKeySequence.Open)
        self._act(m, "保存", self.save, QKeySequence.Save)
        self._act(m, "名前を付けて保存…", self.save_as, QKeySequence.SaveAs)
        m.addSeparator()
        self._act(m, "書き出し（WAV / MP3 / MIDI / 楽譜）…", self.export, "Ctrl+E")
        self._act(m, "印刷・PDF（楽譜・パート譜・コード譜）…", self.print_dialog, QKeySequence.Print)
        m.addSeparator()
        self._act(m, "終了", self.close, QKeySequence.Quit)
        e = mb.addMenu("編集")
        u = self.undo.createUndoAction(self, "元に戻す")
        u.setShortcut(QKeySequence.Undo)
        r = self.undo.createRedoAction(self, "やり直し")
        r.setShortcut(QKeySequence.Redo)
        e.addAction(u)
        e.addAction(r)
        e.addSeparator()
        self._act(e, "選択中の音符を削除", lambda: self._roll_key(Qt.Key_Delete))
        self._act(e, "この楽器の音符をすべて削除", self.clear_track)
        imp = mb.addMenu("読み取り")
        self._act(imp, "鼻歌・マイク・MIDIキーボード・音声ファイルから作る…", self.record_dialog, "Ctrl+R")
        self._act(imp, "音楽ファイルを楽器別に分けて楽譜にする…", self.separate_dialog, "Ctrl+Shift+R")
        self._act(imp, "写真・PDF の楽譜から作る（複数ページ可・傾き自動補正）…", self.read_score_image, "Ctrl+Shift+O")
        self._act(imp, "スキャナから楽譜を読み取る…", self.scan_score)
        self.menus["read"] = imp
        s = mb.addMenu("設定")
        self.menus["settings"] = s
        self._act(s, "出力デバイス・音質・音源…", self.open_settings)
        self._act(s, "AIの設定（APIキー）…", self.open_ai_settings)
        h = mb.addMenu("ヘルプ")
        self.menus["help"] = h
        self._act(h, "使い方ガイド（画面を光らせて説明）…", self.tutorial, QKeySequence.HelpContents)
        self._act(h, "使い方（文章）", self.show_help)
        self._act(h, "バージョン情報", lambda: QMessageBox.about(
            self, APP_TITLE, f"{APP_TITLE} {VERSION}\n音源エンジン: FluidSynth\n楽譜: Verovio / music21"))
        sp = QAction(self)
        sp.setShortcut(Qt.Key_Space)
        sp.setShortcutContext(Qt.ApplicationShortcut)
        sp.triggered.connect(self.toggle_play)
        self.addAction(sp)

    def _act(self, menu, text, slot, sc=None):
        a = menu.addAction(text)
        a.triggered.connect(slot)
        if sc:
            a.setShortcut(QKeySequence(sc))
        return a

    def _roll_key(self, key):
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtCore import QEvent
        self.roll.keyPressEvent(QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier))

    # ================= 曲 =================
    def load_song(self, song: Song, path: Path | None = None):
        self.stop()
        self.song = song
        self.path = path
        self.undo.clear()
        self._snap = song.to_dict()
        self.dirty = False
        self._sync_header()
        cur = 0
        self.tracks.set_song(song, cur)
        self.roll.set_song(song)
        self.roll.set_track(cur)
        self.roll.playhead = 0
        self.roll.cursor = 0
        mel = [n.pitch for t in song.tracks if not t.drum for n in t.notes]
        self.roll.center_on_pitch(int(sum(mel) / len(mel)) if mel else 60)
        self.roll_panel.sync_bars()
        self._invalidate()
        self._update_title()
        self._apply_live_track()

    def restore(self, d: dict):
        cur = self.tracks.current
        self.song = Song.from_dict(d)
        self._snap = d
        self._sync_header()
        self.tracks.set_song(self.song, min(cur, len(self.song.tracks) - 1))
        self.roll.set_song(self.song)
        self.roll.set_track(self.tracks.current)
        self._invalidate()
        self.dirty = True
        self._update_title()

    def commit(self, text: str = "編集"):
        new = self.song.to_dict()
        if new == self._snap:
            return
        self.undo.push(SnapCmd(self, self._snap, new, text))
        self._snap = new
        self.dirty = True
        self._invalidate()
        self._update_title()
        self.roll_panel.sync_bars()

    def _sync_header(self):
        s = self.song
        for w in (self.tempo, self.ts, self.key):
            w.blockSignals(True)
        self.tempo.setValue(s.tempo)
        self.ts.setCurrentText(f"{s.beats_per_bar}/{s.beat_unit}")
        i = self.key.findData(s.key)
        self.key.setCurrentIndex(max(0, i))
        for w in (self.tempo, self.ts, self.key):
            w.blockSignals(False)

    def _update_title(self):
        name = self.path.name if self.path else self.song.title
        self.setWindowTitle(f"{'● ' if self.dirty else ''}{name} — {APP_TITLE}")

    def _tempo(self):
        if abs(self.tempo.value() - self.song.tempo) > 1e-6:
            self.song.tempo = self.tempo.value()
            self.commit("テンポを変更")

    def _timesig(self, t):
        a, b = t.split("/")
        if (int(a), int(b)) != (self.song.beats_per_bar, self.song.beat_unit):
            self.song.beats_per_bar, self.song.beat_unit = int(a), int(b)
            self.commit("拍子を変更")
            self.roll.update()

    def _key(self, *_):
        k = self.key.currentData()
        if k != self.song.key:
            self.song.key = k
            self.commit("調を変更")

    # ================= トラック =================
    def select_track(self, i: int):
        self.roll.set_track(i)
        self._apply_live_track()
        t = self.song.tracks[i] if 0 <= i < len(self.song.tracks) else None
        if t and t.notes:
            ps = [n.pitch for n in t.notes]
            self.roll.center_on_pitch(int(sum(ps) / len(ps)))
            self.roll_panel.sync_bars()

    def add_track(self):
        dlg = InstrumentDialog(0, False, self._preview_instrument, self)
        if dlg.exec():
            from ..engine.instruments import instrument_name
            if dlg.is_voice and dlg.voice:
                vid, label = dlg.voice
                t = Track(name=label.split("（")[0], program=0, voice=vid, voice_name=label, reverb=0.0)
            else:
                t = Track(name=instrument_name(dlg.program, dlg.drum), program=dlg.program, drum=dlg.drum)
            self.song.tracks.append(t)
            self.commit("楽器を追加")
            self.tracks.set_song(self.song, len(self.song.tracks) - 1)
            self.select_track(len(self.song.tracks) - 1)
            self.roll.center_on_pitch(40 if dlg.drum else 66 if t.voice else 60)
            if t.voice:
                self.statusBar().showMessage("歌声トラックを追加しました。メロディの音符を置いて「📝 歌詞を入れる」を押してください", 8000)
        self._apply_live_track()

    def delete_track(self, i: int):
        t = self.song.tracks[i]
        if t.notes and QMessageBox.question(self, "確認", f"「{t.name}」を削除しますか？") != QMessageBox.Yes:
            return
        del self.song.tracks[i]
        self.commit("楽器を削除")
        self.tracks.set_song(self.song, max(0, i - 1))
        self.roll.set_track(self.tracks.current)

    def pick_instrument(self, i: int):
        t = self.song.tracks[i]
        dlg = InstrumentDialog(t.program, t.drum, self._preview_instrument, self)
        if dlg.exec():
            from ..engine.instruments import instrument_name, GM_JA, DRUM_KITS
            old_default = (t.name in GM_JA or t.name in DRUM_KITS.values()
                           or (t.voice_name and t.name == t.voice_name.split("（")[0]))
            changed = False
            if dlg.is_voice and dlg.voice:
                if t.voice != dlg.voice[0]:
                    t.voice, t.voice_name = dlg.voice
                    t.drum = False
                    if old_default:
                        t.name = t.voice_name.split("（")[0]
                    changed = True
            elif (dlg.program, dlg.drum, 0) != (t.program, t.drum, t.voice):
                t.program, t.drum, t.voice, t.voice_name = dlg.program, dlg.drum, 0, ""
                if old_default:
                    t.name = instrument_name(t.program, t.drum)
                changed = True
            if changed:
                self.commit("楽器を変更")
                self.tracks.set_song(self.song, i)
                self.roll.update()
        self._apply_live_track()

    def edit_lyrics(self, i: int):
        t = self.song.tracks[i]
        if not voicevox.melody_notes(t):
            QMessageBox.information(self, "歌詞", "先にメロディの音符を置いてください。")
            return
        dlg = LyricsDialog(t, self)
        if dlg.exec():
            used, extra = voicevox.assign_lyrics(t, dlg.text())
            self.commit("歌詞を設定")
            self.roll.update()
            self._invalidate()
            msg = f"歌詞を {used} 音に割り当てました"
            if extra:
                msg += f"（歌詞が {extra} 音分あまりました）"
            self.statusBar().showMessage(msg, 6000)

    def clear_track(self):
        t = self.roll.cur_track()
        if t and t.notes and QMessageBox.question(self, "確認", f"「{t.name}」の音符をすべて消しますか？") == QMessageBox.Yes:
            t.notes.clear()
            self.commit("すべて削除")
            self.roll.update()

    # ================= 入力 =================
    def set_note_len(self, v: float):
        self._base_len = v
        for b, ln in self.len_btns:
            b.setChecked(ln == v)
        self._apply_len()

    def _apply_len(self):
        self.roll.note_len = self._base_len * (1.5 if self.dot.isChecked() else 1.0)
        self.roll.update()

    def _step_mode(self, on: bool):
        self.roll.show_cursor = on
        if on:
            self.roll.cursor = round(self.roll.playhead / 0.25) * 0.25
        self.roll.update()

    def _octave(self, d):
        self.kbd.set_octave(self.kbd.base_octave + d)
        self.settings.octave = self.kbd.base_octave

    # ---- MIDIキーボード・録音 ----
    def open_midi(self, name: str) -> str:
        err = self.midi.open(name) if name else ""
        if not err:
            self.settings.midi_in = name
        return err

    def _midi_live(self, on, pitch, vel, t):
        if on:
            self.kbd.press(pitch)
        else:
            self.kbd.release(pitch)

    def record_dialog(self):
        from .record import RecordDialog
        dlg = RecordDialog(self)
        if dlg.exec() and dlg.notes:
            from ..engine.instruments import instrument_name
            t = Track(name="録音メロディ" if dlg.mode.currentIndex() == 0 else "録音ピアノ", program=0)
            t.notes = dlg.notes
            if dlg.set_tempo:
                self.song.tempo = dlg.tempo
                self._sync_header()
            self.song.tracks.append(t)
            self.commit("録音から作成")
            self.tracks.set_song(self.song, len(self.song.tracks) - 1)
            self.select_track(len(self.song.tracks) - 1)
            self.roll.center_on_pitch(int(sum(n.pitch for n in t.notes) / len(t.notes)))
            self.statusBar().showMessage("録音から楽譜を作りました。楽器の変更や音符の手直しができます", 8000)
            self._apply_live_track()

    def read_score_image(self):
        from ..engine import omr
        if not omr.available():
            QMessageBox.warning(self, "読み取れません", "楽譜を読む部品が入っていません。")
            return
        if not self.maybe_save():
            return
        ps, _ = QFileDialog.getOpenFileNames(
            self, "楽譜の写真・PDFを選ぶ（複数ページはまとめて選べます）", self.settings.last_dir,
            "楽譜の画像・PDF (*.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp *.pdf)")
        if not ps:
            return
        self.settings.last_dir = str(Path(ps[0]).parent)
        self._omr(sorted(ps) if len(ps) > 1 else ps)

    def scan_score(self):
        from ..engine import omr, scanner
        if not scanner.available():
            QMessageBox.information(self, "スキャナ", "スキャナは Windows でのみ使えます。")
            return
        if not omr.available() or not self.maybe_save():
            return
        import tempfile
        d = Path(tempfile.mkdtemp(prefix="md_scan_"))
        pages = []
        while True:
            try:
                p = scanner.scan_page(str(d / f"page{len(pages) + 1:02d}.png"))
            except RuntimeError as e:
                QMessageBox.warning(self, "スキャナ", str(e))
                break
            if not p:
                break
            pages.append(p)
            if QMessageBox.question(self, "スキャナ", f"{len(pages)} ページ読み取りました。\n続けて次のページもスキャンしますか？") \
                    != QMessageBox.Yes:
                break
        if pages:
            self._omr(pages)

    def _omr(self, paths: list[str]):
        from ..engine import omr
        prog = QProgressDialog(f"楽譜を読み取っています…（{len(paths)} ファイル。1ページ数秒〜1分）", "やめる", 0, 100, self)
        prog.setWindowModality(Qt.WindowModal)
        prog.setMinimumDuration(0)
        prog.setValue(0)

        def done(song):
            prog.close()
            self.load_song(song, None)
            self.dirty = True
            self._update_title()
            n = sum(len(t.notes) for t in song.tracks)
            self.statusBar().showMessage(
                f"{n} 個の音符を読み取りました。間違いは、五線譜タブかピアノロールで直してください", 12000)

        w = workers.start(self, lambda progress=None, cancel=None: omr.recognize_files(paths, progress, cancel),
                          on_done=done,
                          on_fail=lambda m: (prog.close(), m and QMessageBox.warning(self, "読み取れません", m)),
                          on_progress=lambda f: prog.setValue(int(f * 100)))
        prog.canceled.connect(w.cancel.set)

    def separate_dialog(self):
        from .separate_dlg import SeparateDialog
        dlg = SeparateDialog(self)
        if dlg.exec() and dlg.tracks:
            if dlg.set_tempo:
                self.song.tempo = dlg.tempo
                self._sync_header()
            self.song.tracks.extend(dlg.tracks)
            self.commit("音楽ファイルから作成")
            n = len(self.song.tracks)
            self.tracks.set_song(self.song, n - len(dlg.tracks))
            self.select_track(n - len(dlg.tracks))
            self.statusBar().showMessage("楽器ごとの楽譜を作りました。聞き比べて手直ししてください", 8000)
            self._apply_live_track()

    def _kbd_on(self, pitch):
        self._live_on(pitch, 100)
        if self.step_b.isChecked():
            t = self.roll.cur_track()
            if not t:
                return
            if self._step_chord_start is not None and len(self.kbd.held) > 1:
                start = self._step_chord_start
            else:
                start = self.roll.cursor
                self._step_chord_start = start
                self.roll.cursor = start + self.roll.note_len
            t.notes.append(Note(start, self.roll.note_len * 0.98 if not t.drum else 0.25, pitch, 100))
            t.sort()
            self.roll.ensure_beat_visible(self.roll.cursor)
            self.roll.update()

    def _kbd_off(self, pitch):
        self._live_off(pitch)
        if self.step_b.isChecked() and not self.kbd.held:
            self._step_chord_start = None
            self.commit("鍵盤で入力")

    def keyPressEvent(self, e):
        if not e.isAutoRepeat() and not (e.modifiers() & (Qt.ControlModifier | Qt.AltModifier)):
            if self.kbd.pc_key(e.key(), True):
                return
        if self.step_b.isChecked() and e.key() == Qt.Key_Backspace:
            t = self.roll.cur_track()
            if t and t.notes:
                last = max(t.notes, key=lambda n: n.start)
                t.notes.remove(last)
                self.roll.cursor = last.start
                self.commit("1つ戻す")
                self.roll.update()
            return
        super().keyPressEvent(e)

    def keyReleaseEvent(self, e):
        if not e.isAutoRepeat() and self.kbd.pc_key(e.key(), False):
            return
        super().keyReleaseEvent(e)

    # ================= オーディオ =================
    def _find_device(self):
        if not self.settings.device_name:
            return None
        for d in audio.list_output_devices():
            if d["name"] == self.settings.device_name and d["api"] == self.settings.device_api:
                return d["index"]
        return None

    def start_audio(self) -> str | None:
        if self.engine:
            self.engine.stop_stream()
            self.engine = None
        self.sf2 = self.settings.resolve_soundfont()
        if not self.sf2:
            self.audio_l.setText("⚠ 音源(.sf2)が見つかりません（設定で選んでください）")
            return "音源がありません"
        try:
            eng = audio.AudioEngine(self.sf2, self.settings.sample_rate, self._find_device(),
                                    self.settings.blocksize, self.settings.exclusive)
            eng.start()
        except Exception as e:
            self.audio_l.setText(f"⚠ 音源エラー: {e}")
            return str(e)
        self.engine = eng
        if eng.error:
            self.audio_l.setText(f"⚠ 音が出せません: {eng.error[:60]}")
            return eng.error
        self.audio_l.setText(f"🔊 {self.settings.sample_rate/1000:g}kHz  {Path(self.sf2).stem}")
        self._apply_live_track()
        return None

    def _configure_voicevox(self):
        voicevox.service.configure(self.settings.voicevox_url, self.settings.voicevox_exe,
                                   self.settings.voicevox_teacher)

    def _apply_live_track(self):
        t = self.roll.cur_track()
        if self.engine and t:
            self.engine.set_live_track(t)

    def _preview_instrument(self, program, drum):
        if not self.engine:
            return
        self.engine.set_live_track(Track(program=program, drum=drum))
        seq = [36, 38, 42, 38] if drum else [60, 64, 67, 72]
        for i, p in enumerate(seq):
            QTimer.singleShot(i * 160, lambda p=p: self.engine and self.engine.note_on(p, 100))
            QTimer.singleShot(i * 160 + 600, lambda p=p: self.engine and self.engine.note_off(p))

    def _live_on(self, p, v):
        if self.engine:
            self.engine.note_on(p, v)

    def _live_off(self, p):
        if self.engine:
            self.engine.note_off(p)

    def _song_key(self):
        h = hashlib.sha1(json.dumps(self.song.to_dict(), sort_keys=True).encode()).hexdigest()
        return (h, self.sf2, self.settings.sample_rate)

    def _invalidate(self):
        self._score_dirty = True
        if self.tabs.currentWidget() is self.score:
            QTimer.singleShot(0, self.refresh_score)

    def _live_changed(self):
        self.relive.start(350)

    def _restart_if_playing(self):
        if self.engine and self.engine.playing:
            self.play(restart=True)

    def toggle_play(self):
        if self.engine and self.engine.playing:
            self.stop()
        else:
            self.play()

    def play(self, restart: bool = False):
        if not self.engine:
            err = self.start_audio()
            if err:
                QMessageBox.warning(self, "再生できません", err)
                return
        if restart and self.engine.playing:
            self.roll.playhead = self.current_beat()
        key = self._song_key()
        if key == self._cache_key and self._cache_buf is not None:
            self._start_buffer()
            return
        if self._rendering:
            self._rendering.cancel.set()
        self.statusBar().showMessage("音を準備しています…")
        self.play_b.setEnabled(False)
        song = self.song.clone()
        self._rendering = workers.start(
            self, render_song, song, self.sf2, self.settings.sample_rate,
            on_done=lambda buf, k=key: self._rendered(buf, k),
            on_fail=self._render_failed,
            on_progress=lambda f: self.statusBar().showMessage(f"音を準備しています… {int(f*100)}%"))

    def _rendered(self, buf, key):
        self._rendering = None
        self.play_b.setEnabled(True)
        self._cache_key, self._cache_buf = key, buf
        self.statusBar().clearMessage()
        self._start_buffer()

    def _render_failed(self, msg):
        self._rendering = None
        self.play_b.setEnabled(True)
        self.statusBar().clearMessage()
        if msg:
            QMessageBox.warning(self, "再生できません", msg)

    def _start_buffer(self):
        sr = self.settings.sample_rate
        frame = int(self.song.beats_to_seconds(self.roll.playhead) * sr)
        if frame >= len(self._cache_buf) - sr // 10:
            frame = 0
            self.roll.playhead = 0
        self.engine.play(self._cache_buf, frame)
        self.play_b.setText("❚❚ 一時停止")

    def stop(self):
        if self.engine and self.engine.playing:
            self.roll.playhead = self.current_beat()
            self.engine.stop()
        if hasattr(self, "play_b"):
            self.play_b.setText("▶ 再生")
            self.roll.update()

    def rewind(self):
        playing = self.engine and self.engine.playing
        self.stop()
        self.roll.playhead = 0
        self.roll.ensure_beat_visible(0)
        self.roll.update()
        if playing:
            self.play()

    def seek(self, beat: float):
        playing = self.engine and self.engine.playing
        if playing:
            self.engine.stop()
        self.roll.playhead = beat
        if self.step_b.isChecked():
            self.roll.cursor = beat
        self.roll.update()
        if playing:
            self.play()

    def current_beat(self) -> float:
        if self.engine and self._cache_buf is not None:
            return self.song.seconds_to_beats(self.engine.position_frames / self.settings.sample_rate)
        return self.roll.playhead

    def _tick(self):
        if self.engine and self.engine.playing:
            b = self.current_beat()
            self.roll.playhead = b
            self.roll.ensure_beat_visible(b)
            self.roll.update()
            if self.tabs.currentWidget() is self.score:
                self.score.set_playhead(b)
        elif self.play_b.text() != "▶ 再生" and not (self.engine and self.engine.playing):
            self.play_b.setText("▶ 再生")
        b = self.roll.playhead
        bl = self.song.bar_length
        bar = int(b // bl) + 1
        beat = (b % bl) / (4.0 / self.song.beat_unit) + 1
        sec = self.song.beats_to_seconds(b)
        self.pos_l.setText(f"  {bar} 小節 {beat:.1f} 拍   {int(sec//60)}:{sec%60:04.1f}  ")

    # ================= 楽譜タブ =================
    def _tab(self, i):
        self.input_bar.setVisible(self.tabs.widget(i) is not self.score)
        if self.tabs.widget(i) is self.score and getattr(self, "_score_dirty", True):
            self.refresh_score()

    def refresh_score(self):
        self._score_dirty = False
        if not self.song.tracks:
            self.score.show_message("楽器がありません。「＋ 楽器を追加」で追加してください。")
            return
        self.score.refresh()

    def _warm_up(self):
        """楽譜用の部品（music21 / Verovio）は読み込みが重いので、起動後に裏で先に読んでおく。"""
        def job(progress=None, cancel=None):
            import music21  # noqa: F401
            import verovio  # noqa: F401
            from ..engine import notation  # noqa: F401
            return True
        workers.start(self, job)

    def _score_edited(self, text: str):
        self.commit(text)
        self.roll.update()
        self.score.refresh()

    def _score_track(self, ti: int):
        if ti != self.tracks.current and 0 <= ti < len(self.song.tracks):
            self.tracks.select(ti)

    def _score_preview(self, ti: int, pitch: int):
        if not self.engine or not (0 <= ti < len(self.song.tracks)):
            return
        self.engine.set_live_track(self.song.tracks[ti])
        self.engine.note_on(pitch, 100)
        QTimer.singleShot(380, lambda p=pitch: self.engine and self.engine.note_off(p))

    # ================= ファイル =================
    def maybe_save(self) -> bool:
        if not self.dirty:
            return True
        r = QMessageBox.question(self, "保存", "変更を保存しますか？",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Save:
            return self.save()
        return r == QMessageBox.Discard

    def new_song(self):
        if not self.maybe_save():
            return
        title, ok = QInputDialog.getText(self, "新しい曲", "曲名", text="新しい曲")
        if not ok:
            return
        s = Song(title=title or "新しい曲")
        s.tracks.append(Track(name="ピアノ", program=0))
        self.load_song(s)

    def open_file(self):
        if not self.maybe_save():
            return
        p, _ = QFileDialog.getOpenFileName(self, "開く", self.settings.last_dir, FILE_FILTER)
        if p:
            self.open_path(p)

    def open_path(self, p: str):
        path = Path(p)
        try:
            if path.suffix.lower() in (".mid", ".midi"):
                song = ex.import_midi(path)
                self.load_song(song, None)
            else:
                self.load_song(Song.load(path), path)
            self.settings.last_dir = str(path.parent)
        except Exception as e:
            QMessageBox.warning(self, "開けません", f"{path.name}\n{e}")

    def save(self) -> bool:
        if not self.path:
            return self.save_as()
        try:
            self.song.save(self.path)
            self.dirty = False
            self._update_title()
            self.statusBar().showMessage("保存しました", 2500)
            return True
        except Exception as e:
            QMessageBox.warning(self, "保存できません", str(e))
            return False

    def save_as(self) -> bool:
        d = Path(self.settings.last_dir or Path.home()) / f"{self.song.title}.mdsong"
        p, _ = QFileDialog.getSaveFileName(self, "名前を付けて保存", str(d), "Music Designer 曲ファイル (*.mdsong)")
        if not p:
            return False
        self.path = Path(p) if p.lower().endswith(".mdsong") else Path(p + ".mdsong")
        self.settings.last_dir = str(self.path.parent)
        return self.save()

    def print_dialog(self, pdf_first: bool = False):
        from .printing import PrintDialog
        if not self.song.tracks:
            QMessageBox.information(self, "印刷", "楽器がありません。")
            return
        PrintDialog(self, pdf_first).exec()

    def export(self):
        dlg = ExportDialog(self.settings, self)
        if not dlg.exec():
            return
        kind, sr, depth = dlg.values()
        if kind == "pdf":
            self.print_dialog(True)
            return
        ext = {"wav": "wav", "mp3": "mp3", "mid": "mid", "xml": "musicxml", "stems": "wav",
               "stems_mp3": "mp3", "stems_mid": "mid"}[kind]
        base = Path(self.settings.last_dir or Path.home()) / f"{self.song.title}.{ext}"
        filt = {"wav": "WAV (*.wav)", "mp3": "MP3 (*.mp3)", "mid": "MIDI (*.mid)",
                "xml": "MusicXML (*.musicxml)", "stems": "WAV (*.wav)",
                "stems_mp3": "MP3 (*.mp3)", "stems_mid": "MIDI (*.mid)"}[kind]
        title = ("書き出し先（楽器ごとにファイル名の後ろに楽器名が付きます）"
                 if kind.startswith("stems") else "書き出し")
        p, _ = QFileDialog.getSaveFileName(self, title, str(base), filt)
        if not p:
            return
        path = Path(p)
        if path.suffix.lower() != "." + ext:
            path = path.with_suffix("." + ext)
        self.settings.last_dir = str(path.parent)
        song = self.song.clone()
        sf2 = self.sf2
        if not sf2 and kind in ("wav", "mp3", "stems", "stems_mp3"):
            QMessageBox.warning(self, "書き出せません", "音源(.sf2)がありません")
            return
        prog = QProgressDialog("書き出しています…", "中止", 0, 100, self)
        prog.setWindowModality(Qt.WindowModal)
        prog.setMinimumDuration(0)
        prog.setValue(0)
        w = workers.start(self, export_job, song, sf2, kind, sr, depth, str(path),
                          on_done=lambda files: (prog.close(), self._exported(files)),
                          on_fail=lambda m: (prog.close(), m and QMessageBox.warning(self, "書き出せません", m)),
                          on_progress=lambda f: prog.setValue(int(f * 100)))
        prog.canceled.connect(w.cancel.set)

    def _exported(self, files):
        msg = "書き出しました:\n" + "\n".join(Path(f).name for f in files)
        cr = voicevox.credits(self.song)
        if cr and any(f.lower().endswith((".wav", ".mp3")) for f in files):
            msg += ("\n\n歌声（VOICEVOX）を使っています。公開するときは、次のクレジット表記が必要です：\n"
                    + "\n".join(cr) + "\n（各キャラクターの利用規約もご確認ください）")
        QMessageBox.information(self, "書き出し完了", msg)

    # ================= 設定 =================
    def open_settings(self):
        self.stop()
        old = (self.settings.device_name, self.settings.device_api, self.settings.sample_rate,
               self.settings.blocksize, self.settings.exclusive, self.settings.soundfont)
        dlg = SettingsDialog(self.settings, self._test_tone, self)
        dlg.exec()
        new = (self.settings.device_name, self.settings.device_api, self.settings.sample_rate,
               self.settings.blocksize, self.settings.exclusive, self.settings.soundfont)
        if new != old or not self.engine or self.engine.error:
            self.start_audio()
            self._cache_key = None
        self._configure_voicevox()
        self.settings.save()

    def _test_tone(self):
        err = self.start_audio()
        if err:
            return err
        self._cache_key = None
        self.engine.set_live_track(Track(program=0))
        for i, p in enumerate([60, 64, 67, 72]):
            QTimer.singleShot(i * 180, lambda p=p: self.engine and self.engine.note_on(p, 100))
            QTimer.singleShot(i * 180 + 700, lambda p=p: self.engine and self.engine.note_off(p))
        QTimer.singleShot(1500, self._apply_live_track)
        return None

    # ================= AI =================
    def _toggle_ai(self):
        self.ai_dock.setVisible(self.ai_b.isChecked())
        self.settings.ai_panel = self.ai_b.isChecked()

    def open_ai_settings(self):
        AiSettingsDialog(self.settings, self).exec()
        self.settings.save()
        self.ai_panel.reload_provider()

    def apply_ai_actions(self, actions: list) -> tuple[list, list]:
        """AI の編集を曲に反映（1 回の Ctrl+Z でまとめて戻せる）。"""
        from ..engine import ai as ai_engine
        was_playing = bool(self.engine and self.engine.playing)
        log, errs = ai_engine.apply_actions(self.song, actions)
        if log:
            cur = self.roll.track
            if actions and any(a.get("type") == "add_track" for a in actions):
                cur = len(self.song.tracks) - 1
            cur = max(0, min(cur, len(self.song.tracks) - 1))
            self._sync_header()
            self.commit("AIによる編集")
            self.tracks.set_song(self.song, cur)
            self.roll.set_song(self.song)
            self.roll.set_track(cur)
            self._apply_live_track()
            self.roll_panel.sync_bars()
            self.roll.update()
            if was_playing:
                self._live_changed()
        return log, errs

    # ================= チュートリアル =================
    def maybe_tutorial(self):
        """起動直後：初回は必ず案内する。2回目以降は、本人が「起動時に出す」を選んでいるときだけ。"""
        st = self.settings
        first = not st.tutorial_seen
        if first or st.tutorial_startup:
            QTimer.singleShot(600, lambda: self.tutorial(first=first))

    def tutorial(self, *_args, first: bool = False):
        from . import tutorial as tu
        ov = getattr(self, "_tutorial", None)
        if ov is not None and ov.isVisible():
            ov.close_with("skip")
        self.settings.tutorial_seen = True
        dlg = tu.TopicDialog(self, tu.topics(), first, self.settings.tutorial_startup)
        dlg.exec()
        self.settings.tutorial_startup = dlg.startup.isChecked()
        self.settings.save()
        if dlg.choice:
            self.run_topic(dlg.choice)

    def run_topic(self, tid: str):
        from . import tutorial as tu
        tu.start(self, tid, lambda how: QTimer.singleShot(0, self.tutorial) if how == "more" else None)

    def show_help(self):
        QMessageBox.information(self, "使い方", (
            "【音符を置く】\n"
            " ・上の「音符の長さ」を選んで、マス目をクリック\n"
            " ・音符をドラッグで移動、右端をドラッグで長さ変更\n"
            " ・右クリック（またはダブルクリック）で削除\n"
            " ・↑↓キーで音の高さ、Shift+↑↓で1オクターブ\n\n"
            "【鍵盤で入力】\n"
            " ・「⌨ 鍵盤で入力」をON → 下の鍵盤やPCキー(A W S E D F…)を押すと\n"
            "   緑の線の位置に順番に書き込まれます（同時に押すと和音）\n"
            " ・BackSpace で1つ戻す\n\n"
            "【楽器】\n"
            " ・左の「＋楽器を追加」で楽器を増やす\n"
            " ・🎵ボタンで楽器を変更、音量と定位（左右）を調整\n"
            " ・M＝その楽器を消音、S＝その楽器だけ鳴らす\n\n"
            "【AIに頼む】\n"
            " ・右側の「AI作曲アシスタント」に話しかけるだけで、曲を作ったり直したりできます\n"
            " ・初回は ⚙ から Claude / Gemini / ChatGPT のどれかのAPIキーを入れてください\n\n"
            "【再生・書き出し】\n"
            " ・スペースキーで再生／停止、小節番号の帯をクリックで再生位置\n"
            " ・「書き出し」で WAV / MP3 / MIDI / 楽譜(MusicXML・PDF)\n"
            " ・🖨「印刷」で楽譜・パート譜・コード譜を印刷／PDF保存（Ctrl+P）\n\n"
            "【五線譜・コード】\n"
            " ・「五線譜」タブでクリックして音符を置く・選んで動かす（数字キー1〜5で長さ）\n"
            " ・🎸コードでコード名を入れる、✨で自動、🎹で伴奏づくり、「コード譜」で一覧\n\n"
            "【読み取り】\n"
            " ・写真・PDF・スキャナから楽譜を読む（向き・傾きは自動で補正）\n"
            " ・鼻歌・MIDIキーボード・音楽ファイル（楽器別に分離）から楽譜を作る"))

    # ================= その他 =================
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            p = u.toLocalFile()
            if p.lower().endswith((".mid", ".midi", ".mdsong")) and self.maybe_save():
                self.open_path(p)
                break

    def closeEvent(self, e):
        if not self.maybe_save():
            e.ignore()
            return
        self.stop()
        if self.engine:
            self.engine.stop_stream()
        self.midi.close()
        self.settings.save()
        workers.shutdown()
        voicevox.service.shutdown()
        e.accept()


def export_job(song, sf2, kind, sr, depth, path, progress=None, cancel=None):
    from ..engine.notation import export_musicxml
    path = Path(path)
    if kind == "mid":
        ex.export_midi(song, path)
        return [str(path)]
    if kind == "xml":
        export_musicxml(song, path)
        return [str(path)]
    if kind in ("stems", "stems_mp3", "stems_mid"):
        files = []
        n = len(song.tracks)
        ext = {"stems": "wav", "stems_mp3": "mp3", "stems_mid": "mid"}[kind]
        for i, t in enumerate(song.tracks):
            if not t.notes:
                continue
            if cancel is not None and cancel.is_set():
                break
            safe = "".join(c for c in t.name if c not in '\\/:*?"<>|').strip() or f"track{i+1}"
            fp = path.with_name(f"{path.stem}_{i+1:02d}_{safe}.{ext}")
            if kind == "stems_mid":
                one = song.clone()
                one.tracks = [one.tracks[i]]
                ex.export_midi(one, fp)
            else:
                a = render_song(song, sf2, sr, only_track=i, cancel=cancel,
                                progress=lambda f, i=i: progress((i + f) / n) if progress else None,
                                normalize=False)
                from ..engine.render import safe_level
                a = safe_level(a, max_gain_db=0.0)
                if kind == "stems":
                    ex.write_wav(fp, a, sr, depth)
                else:
                    ex.write_mp3(fp, a, sr)
            files.append(str(fp))
            if progress:
                progress((i + 1) / n)
        return files
    a = render_song(song, sf2, sr, progress=progress, cancel=cancel)
    if kind == "wav":
        ex.write_wav(path, a, sr, depth)
    else:
        ex.write_mp3(path, a, sr)
    return [str(path)]
