"""ハイライト式チュートリアルのテスト。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from scorestudio.config import Settings
from scorestudio.engine.model import demo_song
from scorestudio.gui import tutorial as tu
from scorestudio.gui.mainwindow import MainWindow
from .conftest import pump


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(app, monkeypatch):
    monkeypatch.setattr(Settings, "save", lambda self: None)   # 本物の設定ファイルを汚さない
    w = MainWindow(Settings(), demo_song())
    w.resize(1360, 860)
    w.show()
    pump(100)
    yield w
    ov = getattr(w, "_tutorial", None)
    if ov is not None and ov.isVisible():
        ov.close_with("skip")
    w.dirty = False
    w.close()


def test_all_topics_have_steps_and_targets(win):
    ts = tu.topics()
    assert len(ts) >= 10 and len({t.id for t in ts}) == len(ts)
    for t in ts:
        ov = tu.start(win, t.id)
        assert ov is not None and len(ov.steps) >= 3, t.id
        for i, st in enumerate(ov.steps):
            ov.show_step(i)
            if st.target is not None:
                assert ov.hole is not None, (t.id, i, st.title)       # 光らせる場所が見つかる
            assert win.rect().contains(ov.bubble.geometry()), (t.id, i)  # 吹き出しが画面内
        ov.close_with("done")


def test_navigation_and_finish_signals(win):
    got = []
    ov = tu.start(win, "notes", got.append)
    assert ov.i == 0 and not ov.b_back.isEnabled()
    ov.next()
    ov.next()
    assert ov.i == 2
    ov.back()
    assert ov.i == 1
    for _ in range(10):
        if ov.i == len(ov.steps) - 1:
            break
        ov.next()
    assert ov.b_more.isVisible() and ov.b_next.text().startswith("完了")
    ov.next()
    assert got == ["done"]


def test_escape_skips_and_space_does_not_play(win):
    got = []
    ov = tu.start(win, "overview", got.append)
    ov.setFocus()
    QTest.keyClick(ov, Qt.Key_Space)        # 次へ進むだけ。再生は始まらない
    assert ov.i == 1
    QTest.keyClick(ov, Qt.Key_Left)
    assert ov.i == 0
    QTest.keyClick(ov, Qt.Key_Escape)
    assert got == ["skip"]


def test_prepare_switches_tabs(win):
    ov = tu.start(win, "score")
    assert win.tabs.currentWidget() is win.score
    ov.close_with("skip")
    ov = tu.start(win, "notes")
    assert win.tabs.currentWidget() is win.roll_panel
    ov.close_with("skip")


def test_topic_dialog_returns_choice(win):
    d = tu.TopicDialog(win, tu.topics(), True, False)
    btns = [b for b in d.findChildren(QPushButton) if "録音" in b.text() or "鼻歌" in b.text()]
    assert btns
    btns[0].click()
    assert d.choice == "record"
    assert d.startup.isChecked() is False


def test_first_run_always_then_choice(win, monkeypatch):
    calls = []
    monkeypatch.setattr(win, "tutorial", lambda *a, **k: calls.append(k.get("first")))
    # 初回：必ず出す
    win.settings.tutorial_seen = False
    win.settings.tutorial_startup = False
    win.maybe_tutorial()
    pump(900)
    assert calls == [True]
    # 2回目以降：選んでいなければ出さない
    calls.clear()
    win.settings.tutorial_seen = True
    win.maybe_tutorial()
    pump(900)
    assert calls == []
    # 「起動時に出す」を選んでいれば出す
    win.settings.tutorial_startup = True
    win.maybe_tutorial()
    pump(900)
    assert calls == [False]


def test_tutorial_flow_saves_choice_and_runs(win, monkeypatch):
    def fake_exec(self):
        self.choice = "ai"
        self.startup.setChecked(True)
        return 1
    monkeypatch.setattr(tu.TopicDialog, "exec", fake_exec)
    win.settings.tutorial_seen = False
    win.tutorial(first=True)
    assert win.settings.tutorial_seen and win.settings.tutorial_startup
    ov = win._tutorial
    assert ov.isVisible() and ov.title.startswith("AI")
    assert win.ai_dock.isVisible()
    ov.close_with("skip")


def test_more_returns_to_topic_menu(win, monkeypatch):
    seen = []
    monkeypatch.setattr(win, "tutorial", lambda *a, **k: seen.append(1))
    win.run_topic("output")
    win._tutorial.close_with("more")
    pump(100)
    assert seen == [1]


def test_reopen_after_finished_overlay_deleted(win, monkeypatch):
    """1回見終えたあとにもう一度ガイドを開いても、削除済みの画面に触らない（実機で出たエラーの再発防止）。"""
    from PySide6.QtCore import QCoreApplication, QEvent
    monkeypatch.setattr(tu.TopicDialog, "exec", lambda self: setattr(self, "choice", "notes") or 1)
    for how in ("done", "skip"):
        win.tutorial()
        assert tu.active(win) is not None
        win._tutorial.close_with(how)
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)   # 画面の実体を本当に消す
        pump(50)
        win.tutorial()                     # ここで以前は「already deleted」で落ちた
        assert tu.active(win) is not None
        tu.active(win).close_with("skip")
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    # 見ている途中でもう一度開いた場合
    win.tutorial()
    first = tu.active(win)
    win.tutorial()
    assert tu.active(win) is not first
    tu.active(win).close_with("skip")
