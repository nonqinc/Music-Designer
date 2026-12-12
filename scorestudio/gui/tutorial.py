"""ハイライト式チュートリアル。

画面を暗くして、説明したい場所だけを明るく抜き、そばに吹き出しを出す。
最初に「何を知りたいですか？」と質問し、選んだトピックだけを案内する。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from PySide6.QtCore import Qt, QRect, QPoint, QEvent, QRectF, Signal
from PySide6.QtGui import QPainter, QColor, QPainterPath, QPen, QPolygon, QBrush
from PySide6.QtWidgets import (QWidget, QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QCheckBox,
                               QFrame, QGridLayout, QToolBar)

ACCENT = QColor("#4F8CFF")
BUBBLE_BG = "#2E333D"


@dataclass
class Step:
    title: str
    text: str
    target: Callable | None = None      # 明るく抜く場所：ウィジェット／QRect／それらのリスト を返す関数
    prepare: Callable | None = None     # この手順の前に画面を整える（タブ切替など）


@dataclass
class Topic:
    id: str
    icon: str
    title: str
    desc: str
    build: Callable = field(repr=False, default=lambda win: [])


# ---------------------------------------------------------------- 場所の取り方
def menu_rect(win, key: str) -> QRect | None:
    """メニューバーの見出し（「読み取り」など）の位置。"""
    m = getattr(win, "menus", {}).get(key)
    if m is None:
        return None
    mb = win.menuBar()
    g = mb.actionGeometry(m.menuAction())
    return QRect(mb.mapTo(win, g.topLeft()), g.size())


def _rect_of(win, t) -> QRect | None:
    items = t if isinstance(t, (list, tuple)) else [t]
    r = None
    for it in items:
        if it is None:
            continue
        if isinstance(it, QRect):
            q = it
        elif it.isVisible():
            q = QRect(it.mapTo(win, QPoint(0, 0)), it.size())
        else:
            continue
        r = q if r is None else r.united(q)
    return r


# ---------------------------------------------------------------- 重ね表示
class TutorialOverlay(QWidget):
    finished = Signal(str)      # "done" 最後まで / "more" 他の説明へ / "skip" やめた

    def __init__(self, win, steps: list[Step], title: str = ""):
        super().__init__(win)
        self.win = win
        self.steps = steps
        self.title = title
        self.i = 0
        self.hole: QRect | None = None
        self.arrow: tuple[str, int] | None = None
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)

        self.bubble = QFrame(self)
        self.bubble.setObjectName("tbubble")
        self.bubble.setStyleSheet(
            f"#tbubble {{ background:{BUBBLE_BG}; border:2px solid #4F8CFF; border-radius:10px; }}"
            "#tbubble QLabel { background:transparent; }")
        self.bubble.setFixedWidth(400)
        v = QVBoxLayout(self.bubble)
        v.setContentsMargins(16, 12, 16, 12)
        v.setSpacing(8)
        top = QHBoxLayout()
        self.l_title = QLabel()
        self.l_title.setStyleSheet("font-size:12pt; font-weight:bold; color:#FFFFFF;")
        self.l_title.setWordWrap(True)
        self.l_prog = QLabel()
        self.l_prog.setStyleSheet("color:#9AA0A6;")
        top.addWidget(self.l_title, 1)
        top.addWidget(self.l_prog)
        v.addLayout(top)
        self.l_text = QLabel()
        self.l_text.setWordWrap(True)
        self.l_text.setTextFormat(Qt.RichText)
        self.l_text.setStyleSheet("color:#E8EAED;")
        v.addWidget(self.l_text)
        row = QHBoxLayout()
        self.b_skip = QPushButton("やめる")
        self.b_back = QPushButton("◀ 戻る")
        self.b_more = QPushButton("他の説明を見る")
        self.b_next = QPushButton("次へ ▶")
        self.b_next.setObjectName("play")
        for b in (self.b_skip, self.b_back, self.b_more, self.b_next):
            b.setFocusPolicy(Qt.NoFocus)
        self.b_skip.clicked.connect(lambda: self.close_with("skip"))
        self.b_back.clicked.connect(self.back)
        self.b_more.clicked.connect(lambda: self.close_with("more"))
        self.b_next.clicked.connect(self.next)
        row.addWidget(self.b_skip)
        row.addStretch(1)
        row.addWidget(self.b_back)
        row.addWidget(self.b_more)
        row.addWidget(self.b_next)
        v.addLayout(row)

        win.installEventFilter(self)
        self.setGeometry(win.rect())
        self.show()
        self.raise_()
        self.setFocus()
        self.show_step(0)

    # ---------- 進行 ----------
    def show_step(self, i: int):
        self.i = max(0, min(i, len(self.steps) - 1))
        st = self.steps[self.i]
        if st.prepare:
            try:
                st.prepare()
            except Exception:
                pass
        last = self.i == len(self.steps) - 1
        self.l_title.setText(st.title)
        self.l_text.setText(st.text)
        self.l_prog.setText(f"{self.i + 1} / {len(self.steps)}")
        self.b_back.setEnabled(self.i > 0)
        self.b_more.setVisible(last)
        self.b_next.setText("完了 ✔" if last else "次へ ▶")
        self.b_skip.setVisible(not last)
        self._layout()
        self.setFocus()

    def next(self):
        if self.i >= len(self.steps) - 1:
            self.close_with("done")
        else:
            self.show_step(self.i + 1)

    def back(self):
        if self.i > 0:
            self.show_step(self.i - 1)

    def close_with(self, how: str):
        try:
            self.win.removeEventFilter(self)
        except Exception:
            pass
        self.hide()
        if getattr(self.win, "_tutorial", None) is self:
            self.win._tutorial = None          # 削除済みの画面を覚えたままにしない
        self.finished.emit(how)
        self.deleteLater()

    # ---------- 配置 ----------
    def _layout(self):
        st = self.steps[self.i]
        self.setGeometry(self.win.rect())
        hole = None
        if st.target is not None:
            try:
                hole = _rect_of(self.win, st.target())
            except Exception:
                hole = None
        self.hole = hole.adjusted(-6, -5, 6, 5) if hole is not None and hole.isValid() else None
        self.bubble.adjustSize()
        bw, bh = self.bubble.width(), self.bubble.height()
        W, H = self.width(), self.height()
        m = 12
        self.arrow = None
        if self.hole is None:
            x, y = (W - bw) // 2, (H - bh) // 2
        else:
            h = self.hole
            gap = 18
            cx = h.center().x()
            x = min(max(cx - bw // 2, m), max(m, W - bw - m))
            if h.bottom() + gap + bh <= H - m:
                y = h.bottom() + gap
                self.arrow = ("up", min(max(cx, x + 24), x + bw - 24))
            elif h.top() - gap - bh >= m:
                y = h.top() - gap - bh
                self.arrow = ("down", min(max(cx, x + 24), x + bw - 24))
            else:                                   # 縦に余裕がない（大きな対象）：横に置く
                y = min(max(h.center().y() - bh // 2, m), max(m, H - bh - m))
                if h.right() + gap + bw <= W - m:
                    x = h.right() + gap
                elif h.left() - gap - bw >= m:
                    x = h.left() - gap - bw
                else:                               # 全面：画面の下に重ねる
                    x, y = (W - bw) // 2, H - bh - m
        self.bubble.move(int(x), int(y))
        self.bubble.raise_()
        self.update()

    # ---------- 描画 ----------
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRect(QRectF(self.rect()))
        if self.hole is not None:
            hole = QPainterPath()
            hole.addRoundedRect(QRectF(self.hole), 8, 8)
            path = path.subtracted(hole)
        p.fillPath(path, QColor(0, 0, 0, 175))
        if self.hole is not None:
            p.setPen(QPen(ACCENT, 3))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(self.hole), 8, 8)
        if self.arrow is not None:
            side, ax = self.arrow
            b = self.bubble.geometry()
            if side == "up":
                y0, y1 = b.top(), b.top() - 14
            else:
                y0, y1 = b.bottom(), b.bottom() + 14
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(ACCENT))
            p.drawPolygon(QPolygon([QPoint(ax - 10, y0), QPoint(ax + 10, y0), QPoint(ax, y1)]))

    # ---------- 入力 ----------
    def mousePressEvent(self, e):
        e.accept()          # 下の画面は触らせない

    def mouseReleaseEvent(self, e):
        e.accept()

    def wheelEvent(self, e):
        e.accept()

    def event(self, e):
        if e.type() == QEvent.ShortcutOverride and e.key() in (
                Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape, Qt.Key_Left, Qt.Key_Right):
            e.accept()      # スペースキーで再生が始まらないように
            return True
        return super().event(e)

    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key_Escape:
            self.close_with("skip")
        elif k in (Qt.Key_Right, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.next()
        elif k == Qt.Key_Left:
            self.back()
        else:
            e.accept()

    def eventFilter(self, obj, ev):
        if obj is self.win and ev.type() in (QEvent.Resize, QEvent.WindowStateChange):
            self._layout()
        return False


# ---------------------------------------------------------------- トピック（質問）画面
class TopicDialog(QDialog):
    """「何を知りたいですか？」。選んだトピックの id が self.choice に入る。"""

    def __init__(self, win, topics: list[Topic], first: bool, startup: bool):
        super().__init__(win)
        self.choice: str | None = None
        self.setWindowTitle("使い方ガイド")
        self.setModal(True)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        head = QLabel("はじめまして！ 何を知りたいですか？" if first else "何を知りたいですか？")
        head.setStyleSheet("font-size:15pt; font-weight:bold;")
        lay.addWidget(head)
        sub = QLabel("選ぶと、実際の画面の上で場所を光らせながら説明します。"
                     "（途中でも Esc キーでやめられます）")
        sub.setObjectName("hint")
        sub.setWordWrap(True)
        lay.addWidget(sub)
        g = QGridLayout()
        g.setSpacing(8)
        for n, t in enumerate(topics):
            b = QPushButton(f"{t.icon}  {t.title}\n{t.desc}")
            b.setMinimumHeight(66)
            b.setMinimumWidth(300)
            b.setStyleSheet("text-align:left; padding:8px 12px;")
            b.clicked.connect(lambda _=False, tid=t.id: self._pick(tid))
            g.addWidget(b, n // 2, n % 2)
        lay.addLayout(g)
        self.startup = QCheckBox("次回からも、起動したときにこの案内を出す")
        self.startup.setChecked(startup)
        lay.addWidget(self.startup)
        note = QLabel("いつでも メニュー「ヘルプ」→「使い方ガイド」 または 上の「❓ ガイド」ボタンから開けます。")
        note.setObjectName("hint")
        note.setWordWrap(True)
        lay.addWidget(note)
        row = QHBoxLayout()
        row.addStretch(1)
        close = QPushButton("今は見ない")
        close.clicked.connect(self.reject)
        row.addWidget(close)
        lay.addLayout(row)

    def _pick(self, tid: str):
        self.choice = tid
        self.accept()


# ---------------------------------------------------------------- 各トピックの手順
def _show_roll(win):
    return lambda: win.tabs.setCurrentWidget(win.roll_panel)


def _show_score(win):
    return lambda: win.tabs.setCurrentWidget(win.score)


def _show_ai(win):
    return lambda: win.ai_dock.setVisible(True)


def _first_row(win, attr=None):
    def f():
        rows = win.tracks.rows
        if not rows:
            return win.tracks
        return getattr(rows[0], attr) if attr else rows[0]
    return f


def build_overview(win) -> list[Step]:
    return [
        Step("画面は4つのエリアです", "まず全体を見ましょう。「次へ」で進みます。\n（矢印キーでも進めます）"
             .replace("\n", "<br>")),
        Step("① 楽器の一覧（左）",
             "曲に入っている楽器が並びます。<b>音量</b>・<b>左右の位置</b>・<b>M（消音）／S（その楽器だけ鳴らす）</b>を楽器ごとに調整できます。",
             lambda: win.tracks, _show_roll(win)),
        Step("② ボタン（上）",
             "再生・テンポ・拍子・調、<b>書き出し</b>、<b>印刷</b>、<b>設定</b>、<b>AI</b>はここです。",
             lambda: win.findChild(QToolBar)),
        Step("③ 入力する画面（中央）",
             "<b>かんたん入力（ピアノロール）</b>と<b>五線譜</b>の2つのタブで、音符を置いたり直したりします。",
             lambda: win.tabs),
        Step("④ 鍵盤（下）",
             "クリックすると音が鳴ります。「⌨ 鍵盤で入力」をONにすると、弾いた音がそのまま譜面に入ります。",
             lambda: win.kbd),
        Step("⑤ 読み取り（メニュー）",
             "鼻歌・写真・PDF・スキャナ・音楽ファイルから譜面を作る機能は、メニューの<b>「読み取り」</b>にあります。",
             lambda: menu_rect(win, "read")),
        Step("以上です", "詳しく知りたい機能は、「他の説明を見る」から選んでください。"),
    ]


def build_notes(win) -> list[Step]:
    return [
        Step("① 音符の長さを選ぶ",
             "置きたい音符の長さをここで選びます（全・2分・4分・8分・16分）。<b>付点</b>で1.5倍になります。",
             lambda: [b for b, _ in win.len_btns] + [win.dot], _show_roll(win)),
        Step("② マス目をクリックして置く",
             "<b>クリック</b>＝音符を置く ／ <b>ドラッグ</b>＝動かす・右端で長さ変更 ／ <b>右クリック</b>＝消す<br>"
             "↑↓キーで音の高さ、Shift+↑↓で1オクターブ。Ctrl+Z で元に戻せます。",
             lambda: win.roll_panel),
        Step("③ 鍵盤で入力する",
             "このボタンを<b>ON</b>にすると、下の鍵盤やパソコンのキー（A W S E D F …）で弾いた音が、"
             "緑の線の位置に順番に書き込まれます。同時に押すと和音になります。BackSpace で1つ戻ります。",
             lambda: win.step_b),
        Step("④ 鍵盤", "MIDIキーボードをつないでいれば、それで弾いても入力できます。◀ ▶ で高さの範囲を動かせます。",
             lambda: win.kbd),
        Step("⑤ 再生して確かめる", "スペースキーでも再生・停止できます。小節番号の帯をクリックすると、そこから再生します。",
             lambda: win.play_b),
    ]


def build_tracks(win) -> list[Step]:
    return [
        Step("① 楽器を増やす", "ここを押すと楽器を追加できます。ピアノ・ギター・ストリングス・ドラム・歌声など、たくさんの中から選べます。",
             lambda: win.tracks.add_b, _show_roll(win)),
        Step("② 楽器を変える", "🎵のボタンを押すと、その楽器の音色を変えられます。",
             _first_row(win, "inst")),
        Step("③ 音量・左右の位置・消音",
             "<b>音量</b>のつまみ、<b>左右の位置（定位）</b>のつまみ、<b>M</b>（その楽器を消す）、<b>S</b>（その楽器だけ鳴らす）。"
             "楽器ごとに調整すると、書き出す音にも反映されます。",
             _first_row(win)),
        Step("④ 楽器ごとの書き出し", "「書き出し」で、全部まとめて／楽器ごとに別々のファイルで、WAV・MP3・MIDI にできます。",
             lambda: win.export_b),
    ]


def build_record(win) -> list[Step]:
    return [
        Step("① メニューから開く",
             "メニュー<b>「読み取り」</b>→<b>「鼻歌・マイク・MIDIキーボード・音声ファイルから作る…」</b>を選びます。"
             "（ショートカット <b>Ctrl+R</b>）",
             lambda: menu_rect(win, "read")),
        Step("② 入力のしかたを選ぶ",
             "開いた画面の「入力」で選びます。<br>"
             "・<b>🎤 マイクで録音</b>：鼻歌・歌・単音の楽器<br>"
             "・<b>📂 音声ファイル</b>：録音済みの音を読み込む<br>"
             "・<b>🎹 MIDIキーボード</b>：弾いたとおりに記録",
             None),
        Step("③ 録音して止める",
             "<b>「● 録音開始」</b>を押して歌う／弾く → <b>「停止」</b>で自動的に譜面になります。"
             "「ざっくり／細かく」で音符の細かさ、「テンポを自動で合わせる」でテンポも合わせられます。"
             "ピアノなどの和音は「ピアノ・和音（実験的）」を選びます。",
             None),
        Step("④ 結果を確認する",
             "「新しい楽器として追加」を押すと、新しい楽器として入ります。間違いはここで直せます（Ctrl+Z で取り消しも可）。",
             lambda: win.roll_panel, _show_roll(win)),
    ]


def build_omr(win) -> list[Step]:
    return [
        Step("① 写真・PDFを読み取る",
             "メニュー<b>「読み取り」</b>→<b>「写真・PDF の楽譜から作る…」</b>（<b>Ctrl+Shift+O</b>）。"
             "写真は<b>複数ページをまとめて</b>選べます。",
             lambda: menu_rect(win, "read")),
        Step("② 向きや傾きは自動で直します",
             "斜めに撮った・横向き・逆さまの楽譜も、自動でまっすぐに直してから読み取ります。"
             "台紙の背景が写っていても大丈夫ですが、<b>明るい場所で、五線がくっきり写る</b>ほど正確です。",
             None),
        Step("③ スキャナから直接読み取る",
             "メニュー<b>「読み取り」</b>→<b>「スキャナから楽譜を読み取る…」</b>。"
             "パソコンにつないだスキャナ・複合機から取り込めます（続けて何ページでも）。",
             lambda: menu_rect(win, "read")),
        Step("④ 読み取り結果を確認して直す",
             "読み取れたら<b>「五線譜」タブ</b>で見比べて、違う音符を直してください。"
             "手書きや傷んだ楽譜は間違いが出ることがあります。",
             lambda: win.tabs.tabBar(), _show_score(win)),
    ]


def build_separate(win) -> list[Step]:
    return [
        Step("① 音楽ファイルを選ぶ",
             "メニュー<b>「読み取り」</b>→<b>「音楽ファイルを楽器別に分けて楽譜にする…」</b>（<b>Ctrl+Shift+R</b>）。"
             "MP3・WAV などの曲から、パートごとの譜面を作ります。",
             lambda: menu_rect(win, "read")),
        Step("② 初回だけダウンロード",
             "分離にはAIモデル（約258MB）が必要です。初回だけ、画面のボタンでダウンロードします（回線によっては数分）。"
             "ボーカル・ギター・ピアノ・ベース・その他・ドラムの<b>6パート</b>に分けます。",
             None),
        Step("③ 音色を聞き分ける",
             "<b>「音色を聞き分けて、近い楽器の音にする」</b>をONにすると、エレキギター・ストリングス・フルートなど、"
             "元の音に近い楽器を自動で選びます。",
             None),
        Step("④ パートごとに聞き比べる",
             "できたパートは楽器の一覧に並びます。<b>S</b>で1パートだけ聞けます。"
             "楽器が違っていたら🎵で変えてください。",
             lambda: win.tracks, _show_roll(win)),
    ]


def build_score(win) -> list[Step]:
    s = win.score
    return [
        Step("① 五線譜タブを開く",
             "<b>「五線譜（見る・直す）」</b>タブで、いまの曲が楽譜として表示されます。",
             lambda: win.tabs.tabBar(), _show_score(win)),
        Step("② 何をするかを選ぶ",
             "<b>✏ 音符を置く</b>：クリックで音符 ／ <b>☝ 選ぶ・動かす</b>：ドラッグで移動 ／ <b>𝄽 休符</b>：クリックで休符。",
             lambda: [s.b_input, s.b_select, s.b_rest]),
        Step("③ 音の長さ", "全・2分・4分・8分・16分（キーボードの数字 1〜5 でも切替）。<b>付点</b>と<b>3連符</b>もここです。",
             lambda: list(s.len_b.values()) + [s.b_dot, s.b_trip]),
        Step("④ ♯♭・声部・削除",
             "<b>♯ ♭ ♮</b>で臨時記号、<b>声部1／2</b>で同じ段に2つの旋律、<b>↕</b>で大譜表の上下の段を入れ替え、<b>🗑</b>で削除。",
             lambda: [s.b_sharp, s.b_flat, s.b_nat, s.b_v1, s.b_v2, s.b_flip, s.b_del]),
        Step("⑤ 楽譜の上で操作する",
             "<b>クリック</b>で置く ／ <b>↑↓</b>で高さ ／ <b>Delete</b>で削除 ／ <b>Ctrl+C / V</b>でコピー・貼り付け。"
             "ト音記号・ヘ音記号などは「この楽器の五線」で変えられます。印刷は <b>Ctrl+P</b>。",
             lambda: s.scroll),
    ]


def build_chords(win) -> list[Step]:
    s = win.score
    return [
        Step("① コードを手で入れる",
             "<b>🎸 コード</b>を押してから、コードを付けたい場所をクリック。"
             "名前（C、Am7、G/B、F#m7-5 など）を入れます。今の調でよく使うコードがボタンで出ます。",
             lambda: s.b_chord, _show_score(win)),
        Step("② コードを自動で付ける",
             "<b>✨ コードを自動で付ける</b>：入っている音符から、コードを推定して入れます。",
             lambda: s.b_auto),
        Step("③ 伴奏を作る",
             "<b>🎹 伴奏を作る</b>：入っているコードから、伴奏とベースを新しい楽器として作ります。"
             "弾き方は6種類（ブロック・4分・8分・アルペジオ・ワルツ・ストローク）。",
             lambda: s.b_acc),
        Step("④ コード譜で見る",
             "<b>「コード譜」</b>に切り替えると、小節ごとのコード表になります。クリックして直せます。"
             "コード譜は印刷・PDFにもできます。",
             lambda: [s.b_vstaff, s.b_vchart]),
    ]


def build_ai(win) -> list[Step]:
    p = win.ai_panel
    return [
        Step("① AIパネルを出す", "このボタンで、AI作曲アシスタントを出したり隠したりできます。",
             lambda: win.ai_b, _show_ai(win)),
        Step("② 最初にAPIキーを入れる",
             "歯車 <b>⚙</b> から、Claude・Gemini・ChatGPT のどれかの<b>APIキー</b>を入れます（使う分だけ）。"
             "キーはこのパソコンの中にだけ保存されます。",
             lambda: p.gear),
        Step("③ 頼みたいことを書く",
             "ここに話しかけるだけで、AIが曲を作ったり直したりします。<br>"
             "例：「明るい8小節のメロディを作って」「ベースを足して」「サビにコードを付けて」<br>"
             "Enterで送信、Shift+Enterで改行。AIの編集は<b>Ctrl+Z</b>1回で全部元に戻せます。",
             lambda: p.input),
    ]


def build_vocal(win) -> list[Step]:
    return [
        Step("① 歌声のトラックを足す",
             "<b>＋楽器を追加</b>を押し、<b>「🎤 歌声（VOICEVOX）」</b>から歌い手を選びます。",
             lambda: win.tracks.add_b, _show_roll(win)),
        Step("② 歌詞を入れる",
             "歌声のトラックの<b>📝 歌詞を入れる</b>で歌詞を入力します（漢字もOK）。"
             "歌詞は音符に1音ずつ順番に割り当てられます。",
             lambda: win.tracks),
        Step("③ 準備とルール",
             "歌わせるには無料の<b>VOICEVOX</b>が必要です（入っていれば自動で起動します。場所は設定で指定できます）。<br>"
             "公開するときは、<b>「VOICEVOX:キャラ名」</b>のクレジット表記が必要です。",
             lambda: win.settings_b),
    ]


def build_output(win) -> list[Step]:
    return [
        Step("① 再生", "スペースキーでも再生・停止。⏮で最初に戻ります。",
             lambda: win.play_b),
        Step("② テンポ・拍子・調", "曲の速さ、拍子、調をここで決めます。",
             lambda: [win.tempo, win.ts, win.key]),
        Step("③ 書き出し",
             "<b>WAV（24bit・最大192kHz）／MP3／MIDI／楽譜（MusicXML・PDF）</b>に書き出せます。"
             "全体まとめても、楽器ごと別々でも書き出せます。",
             lambda: win.export_b),
        Step("④ 印刷・PDF",
             "<b>全パートの楽譜</b>・<b>1つの楽器のパート譜</b>・<b>コード譜</b>を、A4で印刷またはPDFにできます（Ctrl+P）。",
             lambda: win.print_b),
        Step("⑤ 音の出口を選ぶ",
             "<b>⚙ 設定</b>で、再生に使う<b>出力デバイス</b>、音質（ハイレゾ）、音源（SoundFont）を選べます。",
             lambda: win.settings_b),
    ]


def topics() -> list[Topic]:
    return [
        Topic("overview", "🧭", "画面の見かた", "まずはここから。どこに何があるか", build_overview),
        Topic("notes", "🎹", "音符を入れる", "ピアノロール・鍵盤で入力", build_notes),
        Topic("tracks", "🥁", "楽器を増やす・音量・左右", "楽器の追加と、音量・定位の調整", build_tracks),
        Topic("record", "🎤", "鼻歌・演奏から譜面にする", "マイク・MIDIキーボード・音声ファイル", build_record),
        Topic("omr", "📷", "写真・PDF・スキャナから読む", "傾いていてもOK。複数ページ可", build_omr),
        Topic("separate", "🎧", "音楽ファイルを楽器別に分ける", "曲をパートごとの譜面に", build_separate),
        Topic("score", "🎼", "五線譜で見る・直す", "クリックで音符・休符を入力", build_score),
        Topic("chords", "🎸", "コードをつける・伴奏を作る", "自動判定・伴奏生成・コード譜", build_chords),
        Topic("ai", "🤖", "AIに作曲してもらう", "話しかけるだけで作る・直す", build_ai),
        Topic("vocal", "🗣", "歌わせる（VOICEVOX）", "歌詞を入れて歌声にする", build_vocal),
        Topic("output", "📤", "再生・書き出し・印刷", "WAV/MP3/MIDI/PDF・出力デバイス", build_output),
    ]


def active(win) -> "TutorialOverlay | None":
    """いま出ているチュートリアル（なければ None）。削除済みの画面は無いものとして扱う。"""
    ov = getattr(win, "_tutorial", None)
    if ov is None:
        return None
    try:
        import shiboken6
        if not shiboken6.isValid(ov) or not ov.isVisible():
            win._tutorial = None
            return None
    except RuntimeError:
        win._tutorial = None
        return None
    return ov


def start(win, topic_id: str, on_finish: Callable[[str], None] | None = None) -> TutorialOverlay | None:
    t = next((x for x in topics() if x.id == topic_id), None)
    if t is None:
        return None
    old = active(win)
    if old is not None:
        old.close_with("skip")
    ov = TutorialOverlay(win, t.build(win), t.title)
    win._tutorial = ov
    if on_finish:
        ov.finished.connect(on_finish)
    return ov
