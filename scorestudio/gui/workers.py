"""バックグラウンド処理（画面を固まらせない）。"""
from __future__ import annotations

import threading
import traceback

from PySide6.QtCore import QObject, QThread, Signal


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
            res = self.fn(*self.args, progress=self.progress.emit, cancel=self.cancel, **self.kw)
            self.done.emit(res)
        except InterruptedError:
            self.failed.emit("")
        except Exception as e:
            traceback.print_exc()
            self.failed.emit(f"{type(e).__name__}: {e}")


def start(parent, fn, *args, on_done=None, on_fail=None, on_progress=None, **kw) -> Worker:
    th = QThread(parent)
    w = Worker(fn, *args, **kw)
    w.moveToThread(th)
    th.started.connect(w.run)
    if on_done:
        w.done.connect(on_done)
    if on_fail:
        w.failed.connect(on_fail)
    if on_progress:
        w.progress.connect(on_progress)
    w.done.connect(th.quit)
    w.failed.connect(th.quit)
    th.finished.connect(th.deleteLater)
    w._thread = th
    parent._workers = getattr(parent, "_workers", set())
    parent._workers.add(w)
    th.finished.connect(lambda: parent._workers.discard(w))
    th.start()
    return w
