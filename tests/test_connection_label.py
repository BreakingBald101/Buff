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


def test_power_and_signal_stay_with_each_player(monkeypatch):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(ui, "driver_installed", lambda: True)
    monkeypatch.setattr(ui, "driver_active", lambda: True)
    players = [
        dict(player=1, name="SCUF Envision Pro V2", connection="wired", battery=100, charging=3),
        dict(player=2, name="SCUF", connection="wireless", battery=85,
             signal=dict(bars=3, words="strong", ms=89, missed=0, of=20)),
        dict(player=3, name="SCUF Envision Pro V2", connection="wireless", battery=74)]
    note = dict(connected=True, controllers=players)
    w = ui.MainWindow()
    w.show_power(note)
    app.processEvents()
    assert [t.power.text() for t in w.player_tiles] == ["100%", "85%", "74%"]
    a, b, c = w.player_tiles
    assert a.bars.isHidden() and b.signal.text() == "strong" and c.signal.text() == "Checking…"
    players.pop(1)
    players[1]["battery"] = None
    w.show_power(note)
    assert w.player_tiles[1].player.text() == "P3" and w.player_tiles[1].power.text() == "—"
    players.pop()
    w.show_power(note)
    assert w.players_bar.isHidden() and w.power_text.text() == "100% · full"
    w.show_power({})
    assert w.power_icon.isHidden() and not w.player_tiles
