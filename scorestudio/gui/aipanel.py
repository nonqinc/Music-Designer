"""AI 常駐パネル（右側のチャット欄）と、AI 設定ダイアログ。"""
from __future__ import annotations

import html

from PySide6.QtCore import Qt, Signal, QEvent
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QTextBrowser, QPlainTextEdit,
                               QPushButton, QLabel, QComboBox, QDialog, QDialogButtonBox,
                               QGroupBox, QFormLayout, QLineEdit)

from ..config import Settings
from ..engine import ai
from . import workers

SUGGESTIONS = [
    "8小節の明るいメロディを作って",
    "ドラムとベースを足して",
    "サビっぽく盛り上げて",
    "今の曲を解説して、改善案を教えて",
]

WELCOME = ("こんにちは！作曲のお手伝いをします。\n"
           "たとえば「切ない雰囲気のピアノ曲を16小節で」「ベースを足して」「もう少しゆっくりに」のように、"
           "話しかけるだけで曲を作ったり直したりできます。\n"
           "編集は <b>Ctrl+Z</b> でいつでも元に戻せます。")


def bubble(text: str, user: bool) -> str:
    body = html.escape(text).replace("\n", "<br>")
    if user:
        return (f'<table width="100%" cellspacing="0" cellpadding="0"><tr><td width="20%"></td>'
                f'<td style="background:#34518F; color:#fff; padding:8px 10px;">{body}</td></tr></table><br>')
    return (f'<table width="100%" cellspacing="0" cellpadding="0"><tr>'
            f'<td style="background:#2E333D; color:#E8EAED; padding:8px 10px;">{body}</td>'
            f'<td width="12%"></td></tr></table><br>')


class AiPanel(QWidget):
    request_apply = Signal(list)       # actions → MainWindow が曲に適用して (log, errs) を返す
    open_settings = Signal()

    def __init__(self, settings: Settings, get_context, apply_fn, parent=None):
        """get_context() -> (song, current_track)、apply_fn(actions) -> (log, errs)"""
        super().__init__(parent)
        self.settings = settings
        self.get_context = get_context
        self.apply_fn = apply_fn
        self.history: list[dict] = []
        self.busy = False
        self._worker = None
        self._log_html = ""

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        top = QHBoxLayout()
        t = QLabel("🤖 AI作曲アシスタント")
        t.setStyleSheet("font-size: 12pt; font-weight: bold;")
        top.addWidget(t, 1)
        self.prov = QComboBox()
        for k, v in ai.PROVIDERS.items():
            self.prov.addItem(v["label"], k)
        self.prov.setCurrentIndex(max(0, self.prov.findData(settings.ai_provider)))
        self.prov.currentIndexChanged.connect(self._prov_changed)
        top.addWidget(self.prov)
        gear = QPushButton("⚙")
        gear.setFixedWidth(34)
        self.gear = gear
        gear.setToolTip("APIキー・モデルの設定")
        gear.clicked.connect(self.open_settings.emit)
        top.addWidget(gear)
        lay.addLayout(top)

        self.log = QTextBrowser()
        self.log.setOpenExternalLinks(True)
        self.log.setStyleSheet("QTextBrowser { background: #1A1D23; border: none; }")
        lay.addWidget(self.log, 1)

        self.chips = QWidget()
        cl = QVBoxLayout(self.chips)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(4)
        for s in SUGGESTIONS:
            b = QPushButton(s)
            b.setStyleSheet("text-align: left; padding: 6px 10px;")
            b.clicked.connect(lambda _=False, s=s: self._use_suggestion(s))
            cl.addWidget(b)
        lay.addWidget(self.chips)

        self.input = QPlainTextEdit()
        self.input.setPlaceholderText("ここに頼みたいことを書いて Enter（改行は Shift+Enter）")
        self.input.setFixedHeight(76)
        self.input.installEventFilter(self)
        lay.addWidget(self.input)

        row = QHBoxLayout()
        self.status = QLabel("")
        self.status.setObjectName("hint")
        row.addWidget(self.status, 1)
        undo = QPushButton("↩ 取り消す")
        undo.setToolTip("直前の編集を元に戻す（Ctrl+Z と同じ）")
        undo.clicked.connect(self._undo)
        row.addWidget(undo)
        new = QPushButton("🗑 新しい会話")
        new.clicked.connect(self.reset)
        row.addWidget(new)
        self.send_b = QPushButton("送信 ▶")
        self.send_b.setObjectName("play")
        self.send_b.clicked.connect(self.send)
        row.addWidget(self.send_b)
        lay.addLayout(row)
        self.undo_fn = None
        self.reset()

    # ---- 見た目 ----
    def reset(self):
        self.history.clear()
        self._log_html = ""
        self.log.setHtml("")
        self._append(WELCOME_HTML, raw=True)
        self.chips.show()
        self._refresh_key_hint()

    def _append(self, text: str, user: bool = False, raw: bool = False):
        if raw:
            body = text
            self._log_html += (f'<table width="100%" cellspacing="0" cellpadding="0"><tr>'
                               f'<td style="background:#2E333D; color:#E8EAED; padding:8px 10px;">{body}</td>'
                               f'<td width="12%"></td></tr></table><br>')
        else:
            self._log_html += bubble(text, user)
        self.log.setHtml(f'<body style="color:#E8EAED;">{self._log_html}</body>')
        sb = self.log.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _refresh_key_hint(self):
        key = self.settings.ai_keys.get(self.settings.ai_provider, "")
        self.status.setText("" if key else "⚠ ⚙ から APIキーを設定してください")

    def _prov_changed(self):
        self.settings.ai_provider = self.prov.currentData()
        self._refresh_key_hint()

    def reload_provider(self):
        self.prov.blockSignals(True)
        self.prov.setCurrentIndex(max(0, self.prov.findData(self.settings.ai_provider)))
        self.prov.blockSignals(False)
        self._refresh_key_hint()

    def _use_suggestion(self, s: str):
        self.input.setPlainText(s)
        self.send()

    def _undo(self):
        if self.undo_fn:
            self.undo_fn()

    def eventFilter(self, obj, ev):
        if obj is self.input and ev.type() == QEvent.KeyPress:
            if ev.key() in (Qt.Key_Return, Qt.Key_Enter) and not (ev.modifiers() & Qt.ShiftModifier):
                self.send()
                return True
        return super().eventFilter(obj, ev)

    # ---- 送信 ----
    def send(self):
        text = self.input.toPlainText().strip()
        if not text or self.busy:
            return
        prov = self.settings.ai_provider
        key = self.settings.ai_keys.get(prov, "")
        if not key:
            self._append(text, True)
            self._append("APIキーが未設定です。右上の ⚙ から、使うAIのAPIキーを入れてください。")
            self.input.clear()
            self.open_settings.emit()
            return
        self.input.clear()
        self.chips.hide()
        self._append(text, True)
        self.busy = True
        self.send_b.setEnabled(False)
        self.status.setText(f"{ai.PROVIDERS[prov]['label']} が考えています…")
        song, cur = self.get_context()
        song = song.clone()
        model = self.settings.ai_models.get(prov, "") or ai.PROVIDERS[prov]["model"]
        hist = list(self.history)

        def job(progress=None, cancel=None):
            return ai.ask(prov, key, model, hist, song, cur, text)

        self._worker = workers.start(self, job, on_done=lambda r: self._done(text, r),
                                     on_fail=self._failed)

    def _done(self, request: str, result):
        msg, actions, raw = result
        used = ai.USED.pop(self.settings.ai_provider, None)       # 自動で切り替わったモデルを覚える
        if used:
            self.settings.ai_models[self.settings.ai_provider] = used
            self.settings.save()
        self.busy = False
        self.send_b.setEnabled(True)
        self.status.setText("")
        log, errs = ([], [])
        if actions:
            log, errs = self.apply_fn(actions)
        out = msg or ("編集しました。" if log else "")
        if used:
            out += f"\n\n（モデルが使えなかったため、{used} に自動で切り替えました）"
        if log:
            out += "\n\n✅ " + "\n✅ ".join(log)
        if errs:
            out += "\n\n⚠ " + "\n⚠ ".join(errs[:6])
        self._append(out.strip() or "（変更はありませんでした）")
        self.history += [{"role": "user", "content": request},
                         {"role": "assistant", "content": msg or "（編集しました）"}]
        self.history = self.history[-16:]

    def _failed(self, msg: str):
        self.busy = False
        self.send_b.setEnabled(True)
        self.status.setText("")
        self._append("⚠ " + (msg or "失敗しました"))


WELCOME_HTML = html.escape(WELCOME.replace("<b>", "").replace("</b>", "")).replace("\n", "<br>") \
    .replace("Ctrl+Z", "<b>Ctrl+Z</b>")


class AiSettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("AIの設定")
        self.resize(560, 520)
        self.s = settings
        lay = QVBoxLayout(self)
        note = QLabel("使いたいAIの <b>APIキー</b> を入れてください（1つだけでOK）。<br>"
                      "キーはこのパソコンの設定フォルダにだけ保存され、各AIの会社以外には送信されません。<br>"
                      "※ claude.ai などの月額プランとは別に、API の利用料がかかります（Geminiは無料枠あり）。")
        note.setWordWrap(True)
        note.setObjectName("hint")
        lay.addWidget(note)
        self.keys, self.models, self.stat, self.lists = {}, {}, {}, {}
        for k, v in ai.PROVIDERS.items():
            g = QGroupBox(v["label"])
            f = QFormLayout(g)
            key = QLineEdit(settings.ai_keys.get(k, ""))
            key.setEchoMode(QLineEdit.Password)
            key.setPlaceholderText("APIキーを貼り付け")
            f.addRow("APIキー", key)
            mod = QComboBox()
            mod.setEditable(True)
            cur = settings.ai_models.get(k, "") or v["model"]
            saved = ai.filter_models(k, list(settings.ai_model_lists.get(k, [])))
            self.lists[k] = saved
            mod.addItems(saved if cur in saved else [cur] + saved)
            mod.setCurrentText(cur)
            row = QHBoxLayout()
            row.addWidget(mod, 1)
            b = QPushButton("一覧を取得")
            b.setToolTip("キーが正しいかの確認にもなります")
            b.clicked.connect(lambda _=False, k=k: self._fetch(k))
            row.addWidget(b)
            f.addRow("モデル", row)
            st = QLabel(f'<a href="{v["key_url"]}" style="color:#7FB0FF;">APIキーの取得ページ</a>')
            st.setOpenExternalLinks(True)
            f.addRow("", st)
            lay.addWidget(g)
            self.keys[k], self.models[k], self.stat[k] = key, mod, st
        lay.addStretch(1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("保存")
        bb.button(QDialogButtonBox.Cancel).setText("やめる")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _fetch(self, k: str):
        key = self.keys[k].text().strip()
        link = f'<a href="{ai.PROVIDERS[k]["key_url"]}" style="color:#7FB0FF;">APIキーの取得ページ</a>'
        self.stat[k].setText("使えるモデルを確認中…（数十秒かかります）")

        def job(progress=None, cancel=None):
            ids = ai.list_models(k, key)
            if progress:
                progress(0.5)
            good = ai.usable_models(k, key, ids)       # 実際に使えるものだけ
            return good or ids

        def done(ids):
            self.lists[k] = list(ids)
            cur = self.models[k].currentText()
            self.models[k].clear()
            self.models[k].addItems(ids)
            if cur in ids:
                self.models[k].setCurrentText(cur)
            elif ids:
                self.models[k].setCurrentIndex(0)
            self.stat[k].setText(f"✔ 使えるモデルだけ {len(ids)}個 を表示しました　" + link)

        workers.start(self, job, on_done=done,
                      on_fail=lambda m: self.stat[k].setText("✖ " + m.split("\n")[0][:90] + "　" + link))

    def accept(self):
        for k in ai.PROVIDERS:
            self.s.ai_keys[k] = self.keys[k].text().strip()
            self.s.ai_models[k] = self.models[k].currentText().strip()
            if self.lists.get(k):
                self.s.ai_model_lists[k] = list(self.lists[k])
        if not self.s.ai_keys.get(self.s.ai_provider):
            for k in ai.PROVIDERS:
                if self.s.ai_keys.get(k):
                    self.s.ai_provider = k
                    break
        super().accept()
