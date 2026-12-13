import pytest

pytest.importorskip("PySide6")
from buff import gamescreen  # noqa: E402


def test_only_monitors_qt_knows():
    assert gamescreen.pick_output(["DP-2", "DP-3"], "DP-2") == "DP-2"
    assert gamescreen.pick_output(["DP-2", "DP-3"], "HDMI-1") is None
    assert gamescreen.pick_output(["DP-2"], "") is None
    assert gamescreen.pick_output(["DP-2"], None) is None


def test_script_prefers_the_game_window():
    js = gamescreen.SCRIPT % {"service": gamescreen.SERVICE, "path": gamescreen.PATH}
    assert "steam_app_" in js and "game || full || active" in js
    assert gamescreen.SERVICE in js
