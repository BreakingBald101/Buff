"""The Wired / Wireless label at the top of the app."""

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from buff import ui  # noqa: E402


def test_one_controller():
    wired = {"connected": True, "connection": "wired",
             "controllers": [{"player": 1, "connection": "wired"}]}
    assert ui.connection_text(wired) == "Wired"
    wireless = {"connected": True, "connection": "wireless",
                "controllers": [{"player": 1, "connection": "wireless"}]}
    assert ui.connection_text(wireless) == "Wireless"
    assert "wireless" not in ui.controller_summary(wireless)  # said once, in the label


def test_several_controllers():
    note = {"connected": True, "controllers": [{"player": 1, "connection": "wireless"},
                                               {"player": 2, "connection": "wired"}]}
    assert ui.connection_text(note) == "P1 Wireless · P2 Wired"
    assert "P2 wired" in ui.players_text(note)


def test_nothing_when_no_controller_or_driver():
    assert ui.connection_text({"connected": False}) == ""
    assert ui.connection_text({}) == ""
    # an older driver's note, with only the top-level field
    assert ui.connection_text({"connected": True, "connection": "wired"}) == "Wired"


def test_switch_off_button_only_for_a_wireless_controller(monkeypatch):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(ui, "driver_installed", lambda: True)
    monkeypatch.setattr(ui, "driver_active", lambda: True)
    w = ui.MainWindow()
    for note, shown in (
            ({"connected": True, "controllers": [{"player": 1, "connection": "wireless"}]}, True),
            ({"connected": True, "controllers": [{"player": 1, "connection": "wired"}]}, False),
            ({"connected": False}, False)):
        monkeypatch.setattr(ui.status, "read", lambda path=None, n=note: n)
        w.show_driver()
        assert w.off_button.isVisibleTo(w) is shown, note
    w.switch_off()  # asks the driver
    assert ui.status.POWER_OFF_PATH.exists() and not w.off_button.isEnabled()
    ui.status.POWER_OFF_PATH.unlink()
    del app
