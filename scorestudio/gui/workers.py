"""バックグラウンド処理（画面を固まらせない）。

結果の受け取り（on_done / on_fail / on_progress）は必ず画面側のスレッドで実行する。
（ラムダを signal に直接つなぐと作業スレッドで実行されてしまうため、中継用 QObject を挟む）
"""
from __future__ import annotations

import threading
import traceback

from PySide6.QtCore import QObject, QThread, Signal, Slot


def _accepts(fn, name: str) -> bool:
    """関数が引数 name を受け取れるか（受け取れない関数にも安全に仕事を頼めるように）。"""
    import inspect
    try:
        ps = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return True
    return name in ps or any(p.kind == p.VAR_KEYWORD for p in ps.values())


class Worker(QObject):
    progress = Signal(float)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, *args, **kw):
        super().__init__()
        self.fn, self.args, self.kw = fn, args, kw
        self.cancel = threading.Event()

    def run(self):
        try:
            extra = {}
            if _accepts(self.fn, "progress"):
                extra["progress"] = self.progress.emit
            if _accepts(self.fn, "cancel"):
                extra["cancel"] = self.cancel
            res = self.fn(*self.args, **extra, **self.kw)
            self.done.emit(res)
        except InterruptedError:
            self.failed.emit("")
        except Exception as e:
            traceback.print_exc()
            self.failed.emit(f"{type(e).__name__}: {e}")


class _Relay(QObject):
    """画面スレッドに属し、結果を受け取って各コールバックを呼ぶ。"""

    def __init__(self, parent, on_done, on_fail, on_progress):
        super().__init__(parent)
        self.on_done, self.on_fail, self.on_progress = on_done, on_fail, on_progress

    @Slot(object)
    def done(self, r):
        if self.on_done:
            self.on_done(r)

    @Slot(str)
    def failed(self, m):
        if self.on_fail:
            self.on_fail(m)

    @Slot(float)
    def progress(self, f):
        if self.on_progress:
            self.on_progress(f)


_alive: set = set()   # 動作中の (Worker, QThread)。終了するまで破棄されないよう保持する


def shutdown(timeout_ms: int = 3000):
    """終了時：動作中の処理に中止を伝え、スレッドの終了を待つ。"""
    for w in list(_alive):
        w.cancel.set()
        th = w._thread
        th.quit()
        th.wait(timeout_ms)


def wait_all(timeout_ms: int = 5000):
    """テスト用：すべての処理の完了と後始末を待つ。"""
    import time
    from PySide6.QtCore import QCoreApplication
    t0 = time.time()
    while _alive and (time.time() - t0) * 1000 < timeout_ms:
        QCoreApplication.processEvents()
        time.sleep(0.01)
    QCoreApplication.processEvents()


def start(parent, fn, *args, on_done=None, on_fail=None, on_progress=None, **kw) -> Worker:
    th = QThread()          # 親を付けない（親が先に消えても、動作中のスレッドを壊さない）
    w = Worker(fn, *args, **kw)
    relay = _Relay(parent, on_done, on_fail, on_progress)
    w.moveToThread(th)
    th.started.connect(w.run)
    w.done.connect(relay.done)
    w.failed.connect(relay.failed)
    w.progress.connect(relay.progress)
    w.done.connect(th.quit)
    w.failed.connect(th.quit)
    w._thread, w._relay = th, relay
    _alive.add(w)

    def cleanup():
        _alive.discard(w)
        try:
            relay.deleteLater()
        except RuntimeError:
            pass
        th.deleteLater()

    th.finished.connect(cleanup)
    th.start()
    return w
