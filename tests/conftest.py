"""Every test runs with its own settings, runtime and data folders, so no test can touch
the real ones, whatever it forgets to replace."""

import os
import sys
import tempfile

import pytest

_root = tempfile.mkdtemp(prefix="buff-tests-")
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME",
            "XDG_RUNTIME_DIR"):
    os.environ[var] = os.path.join(_root, var.lower())
    os.makedirs(os.environ[var], mode=0o700, exist_ok=True)
assert "buff.tuning" not in sys.modules  # set before Buff decides where its files are


@pytest.fixture(autouse=True)
def _no_desktop_notifications(monkeypatch):
    """Tests never pop up real notifications on the desktop running them."""
    from buff import status
    monkeypatch.setattr(status, "_notify", lambda *a, **k: None)
