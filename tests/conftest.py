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
