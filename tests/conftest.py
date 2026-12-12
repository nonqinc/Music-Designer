import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest


@pytest.fixture(autouse=True)
def _drain_workers():
    yield
    from scorestudio.gui import workers
    workers.wait_all()


def pump(ms: int = 100):
    """画面の処理を進めながら待つ（QTest.qWait と違い、待つ間 Python のロックを手放す）。"""
    import time
    from PySide6.QtCore import QCoreApplication
    end = time.time() + ms / 1000
    while time.time() < end:
        QCoreApplication.processEvents()
        time.sleep(0.005)


# ---- テスト終了時の後片付け ----
# Qt の部品と作業スレッドが残ったまま Python が終わると、まれに終了処理で落ちる（テスト結果とは無関係）。
# 結果を出し終えたあとで、作業スレッドを待ってから、そのまま終了する。
_exit_status = {"code": 0}


def pytest_sessionfinish(session, exitstatus):
    _exit_status["code"] = int(exitstatus)
    try:
        from scorestudio.gui import workers
        workers.wait_all()
    except Exception:
        pass


def pytest_unconfigure(config):
    import os
    import sys
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(_exit_status["code"])
