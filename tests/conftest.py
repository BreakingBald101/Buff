import pytest

from buff import driver


@pytest.fixture(autouse=True)
def _no_real_desktop_mode(tmp_path, monkeypatch):
    """Tests never read or write the real desktop-mode note of a running Buff."""
    monkeypatch.setattr(driver, "DESKTOP_PATH", str(tmp_path / "buff-desktop"))
