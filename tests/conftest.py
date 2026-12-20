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
# Nor can any test reach the desktop's sound system or its services (pactl, pw-cli,
# systemctl --user): a test that forgot to replace one would change the real sound.
for var in ("PULSE_SERVER", "PIPEWIRE_REMOTE"):
    os.environ[var] = os.path.join(_root, "no-sound-here")
os.environ["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=" + os.path.join(_root, "no-bus-here")

# The sound commands are hidden from every test, as on CI (which doesn't install them):
# a test that passes here only because this computer has pactl would fail there.
import shutil  # noqa: E402

_which = shutil.which
SOUND_TOOLS = {"pactl", "amixer", "pw-dump", "pw-cli", "pw-play", "pw-cat", "parec"}
shutil.which = lambda name, *a, **k: None if name in SOUND_TOOLS else _which(name, *a, **k)


@pytest.fixture(autouse=True)
def _no_desktop_notifications(monkeypatch):
    """Tests never pop up real notifications on the desktop running them."""
    from buff import status
    monkeypatch.setattr(status, "_notify", lambda *a, **k: None)


@pytest.fixture(autouse=True)
def _logged_in(monkeypatch):
    """The driver may make its pad, as for someone logged in at the screen. Without this,
    tests of its main loop wait for a login on a computer where nobody is (CI's: for ever)."""
    from buff import driver
    monkeypatch.setattr(driver, "may_create", lambda: True)
