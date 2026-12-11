import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest


@pytest.fixture(autouse=True)
def _drain_workers():
    yield
    from scorestudio.gui import workers
    workers.wait_all()
