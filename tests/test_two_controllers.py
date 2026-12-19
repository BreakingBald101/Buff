"""Two (or more) SCUFs of the same model at once: each keeps its own player, sleep timer,
battery history and sound, and the app shows and tests the one that was picked."""

import json
import os
import types

import pytest

from buff import audio, battery, device, driver, status, tuning
from test_driver import TimerCommands, _session_with, run_players

A, B = "1b1c:3a08@aaaa", "1b1c:3a08@bbbb"
KEYS = {"/dev/hidrawA": A, "/dev/hidrawB": B, "/dev/hidrawA2": A, "/dev/hidrawB2": B}


def restart(monkeypatch, tmp_path, order, **kw):
    """A driver restart that kept its pads, with the players it had written down."""
    monkeypatch.setattr(driver, "PLAYER_ORDER", tmp_path / "order.json")
    driver.PLAYER_ORDER.write_text(json.dumps(order))
    monkeypatch.setattr(driver.sdnotify, "stored_fds", lambda: {"pad": 3})
    return run_players(monkeypatch, {}, look_at=99, stop_at=8, held=True,
                       start=("/dev/hidrawA", "/dev/hidrawB"), keys=KEYS, **kw)


@pytest.mark.parametrize("order, players", [
    ([A, B, None, None], (1, 2)),
    ([B, A, None, None], (2, 1)),  # (B is player 1, though Linux lists A first)
])
def test_twins_keep_their_players_across_a_restart(monkeypatch, tmp_path, order, players):
    _seen, made, *_ = restart(monkeypatch, tmp_path, order)
    assert (made["/dev/hidrawA"].player_no, made["/dev/hidrawB"].player_no) == players
    assert json.loads(driver.PLAYER_ORDER.read_text()) == order  # written down the same


def test_an_older_buffs_player_order_still_works(monkeypatch, tmp_path):
    """It wrote models: twins can't be told apart then, but both must get a player."""
    _seen, made, *_ = restart(monkeypatch, tmp_path, ["1b1c:3a08", "1b1c:3a08", None, None])
    assert (made["/dev/hidrawA"].player_no, made["/dev/hidrawB"].player_no) == (1, 2)


def test_switched_off_and_on_again_it_is_the_same_player(monkeypatch):
    _seen, made, *_ = run_players(monkeypatch, {
        3: [("add", "/dev/hidrawB")],
        9: [("remove", "/dev/hidrawA")], 11: [("remove", "/dev/hidrawB")],
        13: [("add", "/dev/hidrawB2")], 15: [("add", "/dev/hidrawA2")]},
        look_at=99, stop_at=20, keys=KEYS)
    assert made["/dev/hidrawB2"].player_no == 2 and made["/dev/hidrawA2"].player_no == 1


def test_the_sound_follows_player_one(monkeypatch):
    _seen, made, *_ = run_players(monkeypatch, {
        3: [("add", "/dev/hidrawB")], 9: [("remove", "/dev/hidrawA")],
        12: [("add", "/dev/hidrawA2")]}, look_at=99, stop_at=15, keys=KEYS)
    assert made["/dev/hidrawA"].sound == ["take"]
    # B joined, took the sound when player 1 went, and let go when player 1 came back
    assert made["/dev/hidrawB"].sound == ["take", "take", "let go"]
    assert made["/dev/hidrawA2"].sound == ["take"]


def _wireless(who, ms):
    s = _session_with(tuning.Config(sleep=-1))
    s.kind, s.instance, s.commands = "wireless", who, TimerCommands(on=True, ms=ms)
    return s


def test_switching_both_off_puts_each_ones_own_timer_back(tmp_path, monkeypatch):
    monkeypatch.setattr(driver, "SLEEP_RESTORE", tmp_path / "off.json")
    one, two = _wireless(A, 10 * 60000), _wireless(B, 30 * 60000)
    assert one.power_off(1.0) and two.power_off(1.0)
    again = {}
    for who in (B, A):
        assert who in driver.saved_timers()
        s = again[who] = _wireless(who, driver.OFF_TIMER_MS)
        s.apply_sleep()
    assert again[A].commands.timer == (True, 10 * 60000)
    assert again[B].commands.timer == (True, 30 * 60000)
    assert not driver.SLEEP_RESTORE.exists()


def test_a_short_timer_with_nothing_saved_is_put_right(tmp_path, monkeypatch):
    monkeypatch.setattr(driver, "SLEEP_RESTORE", tmp_path / "off.json")
    s = _wireless(A, driver.OFF_TIMER_MS)
    s.apply_sleep()
    assert s.commands.timer == (True, 15 * 60000) and s.sleep_now == 15


def test_batteries_are_learned_apart(tmp_path):
    import time
    path, t = tmp_path / "battery.json", time.time() - 3600
    one, two = battery.Drain(path, A), battery.Drain(path, B)
    for i in range(7):
        one.add(80 - i, False, t + i * 600)
        two.add(50 - 2 * i, False, t + i * 600)
    assert round(one.hours_left()) == 12 and round(two.hours_left()) == 3
    assert len(battery.Drain(path, A).samples) == len(battery.Drain(path, B).samples) == 7


def test_the_app_reads_the_picked_players_controller(monkeypatch):
    monkeypatch.setattr(device, "gamepad_hidraws", lambda: ["/dev/hidraw3", "/dev/hidraw7"])
    assert device.node_of({"player": 2, "node": "/dev/hidraw7"}) == "/dev/hidraw7"
    assert device.node_of({"player": 2, "node": "/dev/hidraw9"}) is None  # gone
    assert device.node_of(None) == "/dev/hidraw3"


def test_each_controllers_own_headset(monkeypatch):
    names = [audio.SINK_PREFIX + "one", audio.SINK_PREFIX + "two"]
    monkeypatch.setattr(audio, "_names", lambda kind: names)
    monkeypatch.setattr(audio, "_list", lambda kind: [
        {"name": n, "properties": {"alsa.card": str(i)}} for i, n in enumerate(names, 4)])
    monkeypatch.setattr(device, "_usb_parent", lambda node: {"/dev/a": "/usb/5-1", "/dev/b": "/usb/5-2"}[node])
    real = os.path.realpath
    monkeypatch.setattr(audio.os.path, "realpath", lambda p, **k: {
        "/sys/class/sound/card4/device": "/usb/5-1/5-1:1.0",
        "/sys/class/sound/card5/device": "/usb/5-2/5-2:1.0"}.get(p) or real(p, **k))
    monkeypatch.setattr(audio, "lead_node", "/dev/b")
    assert audio.sink() == names[1] and audio.sink("/dev/a") == names[0]
    monkeypatch.setattr(audio, "lead_node", None)  # the app: from the driver's note
    monkeypatch.setattr(status, "read", lambda: {"controllers": [
        {"player": 2, "node": "/dev/a"}, {"player": 1, "node": "/dev/b"}]})
    assert audio.sink() == names[1]


def test_the_tray_switches_desktop_mode(monkeypatch, tmp_path):
    monkeypatch.setattr(status, "DESKTOP_ASK_PATH", tmp_path / "buff-desktop-ask")
    note = {"controllers": [{"player": 1, "desktop": False}, {"player": 2, "desktop": False}]}
    monkeypatch.setattr(status, "read", lambda: note)
    status.ask_desktop()
    assert [p.name for p in tmp_path.iterdir()] == ["buff-desktop-ask"]
    status.DESKTOP_ASK_PATH.unlink()
    note["controllers"][1]["desktop"] = True  # on for player 2: off for player 2, not on for 1
    status.ask_desktop()
    assert [p.name for p in tmp_path.iterdir()] == ["buff-desktop-ask-2"]


# -- the app -----------------------------------------------------------------------------------

@pytest.fixture
def ui(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from buff import ui
    ui._app = QApplication.instance() or QApplication([])
    return ui


def test_the_tray_menu_item_reaches_the_driver(ui, monkeypatch):
    from buff import tray
    asked = []
    monkeypatch.setattr(tray.status, "ask_desktop", lambda player=None: asked.append(player))
    monkeypatch.setattr(tray.status, "read", lambda: {"connected": True, "controllers": [{"player": 1}]})
    monkeypatch.setattr(tray, "driver_active", lambda: True)
    t = tray.Tray(ui._app)
    t.build_menu()
    item = next(a for a in t.menu.actions() if a.text().startswith("Desktop mode"))
    item.trigger()  # (Qt passes "checked" along: it was taken for a player number)
    assert asked == [None]


def test_the_lost_twin_is_listed_while_the_other_is_on(ui):
    import time
    now = time.time()
    seen = {A: {"name": "SCUF", "at": now - 600, "player": 1, "battery": 50},
            B: {"name": "SCUF", "at": now - 1500, "player": 2, "battery": 50}}
    assert ui.last_seen_lines(seen, {"1b1c:3a08", A}, now) == [
        "SCUF (was Player 2): last on 25 minutes ago, battery 50%."]


def test_sleep_page_says_each_players_timer(ui, monkeypatch):
    page = ui.SettingsPage()
    monkeypatch.setattr(ui.status, "read", lambda: {"controllers": [
        {"player": 1, "connection": "wireless", "sleep": 10},
        {"player": 2, "connection": "wireless", "sleep": None},
        {"player": 3, "connection": "wired", "sleep": "unknown"}]})
    page.show_sleep_note()
    assert page.sleep_now.text() == "Right now: Player 1 after 10 min, Player 2 never."


def test_a_macro_records_whichever_controller_is_pressed(ui, monkeypatch, tmp_path):
    from buff import macro_dialog, report
    pipes = [str(tmp_path / n) for n in "ab"]
    for p in pipes:
        os.mkfifo(p)
    monkeypatch.setattr(macro_dialog.device, "gamepad_hidraws", lambda: pipes)
    monkeypatch.setattr(macro_dialog.device, "decoder_for", lambda n: types.SimpleNamespace(
        parse=lambda d: report.State(pressed=set() if d == b"0" else {d.decode()})))
    d = macro_dialog.MacroDialog("1", "")
    d.start_record()
    one, two = d.pads
    ends = [os.open(p, os.O_WRONLY) for p in pipes]
    os.write(ends[0], b"0"); d.read(one)
    os.write(ends[1], b"B"); d.read(two)
    os.write(ends[0], b"A"); d.read(one)  # someone else's press isn't part of it
    d.last_change -= 1
    d.stop_record()
    for e in ends:
        os.close(e)
    assert d.text().startswith("B ") and "A" not in d.text() and not d.pads


def test_no_automatic_among_the_buttons(ui):
    page = ui.SettingsPage()
    assert tuning.AUTO_MENU not in page.shift_combos
    assert page.shift_button.findData(tuning.AUTO_MENU) < 0
    assert page.menu_pick.itemText(page.menu_pick.findData("auto")) == "Automatic (G1)"
    assert page.history_pick.itemText(page.history_pick.findData("auto")) == "Automatic (no button)"


def test_every_settings_page_with_settings_can_be_reset(ui):
    page = ui.SettingsPage()
    titles = {page.nav.item(r).text().strip().lstrip("• ") for r in page.nav_page}
    assert set(ui.PAGE_FIELDS) <= titles  # a renamed page mustn't lose its reset and dot
