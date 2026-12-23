import json
import socket
from pathlib import Path

import pytest

from buff import driver, quickmenu, report, tuning

from test_driver import _session_with


def test_send_reaches_a_listener_and_says_when_none(tmp_path):
    path = tmp_path / "m.sock"
    assert not quickmenu.send({"menu": "open"}, path)
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
        s.bind(str(path))
        assert quickmenu.send({"menu": "open"}, path)
        assert json.loads(s.recv(100)) == {"menu": "open"}


def _menu(monkeypatch, cfg, tmp_path=None):
    import tempfile
    monkeypatch.setattr(quickmenu.status, "read", lambda: {"profile": None})
    monkeypatch.setattr(quickmenu.tuning, "load", lambda path: cfg)
    monkeypatch.setattr(quickmenu.audio, "sink", lambda: None)
    monkeypatch.setattr(quickmenu.audio, "source", lambda: None)
    monkeypatch.setattr(quickmenu.audio, "app_volumes", lambda: {"game": None, "chat": None})
    page = Path(tempfile.mkdtemp()) / "page"
    # never write the real settings, whatever a test presses
    monkeypatch.setattr(quickmenu, "save_settings", lambda c, p: None)
    monkeypatch.setattr(quickmenu.profiles, "save", lambda *a, **k: None)
    return quickmenu.Menu(page_file=page)


def _open(m, page):
    m.row = m.ROWS.index("go:" + page)
    m.press("a")
    assert m.page == page


def test_menu_rows_change_settings(monkeypatch):
    cfg = tuning.Config()
    m = _menu(monkeypatch, cfg)
    assert m.value("volume") == "no sound output"
    _open(m, "sound")
    assert m.page_file.read_text() == "sound"
    m.row = m.ROWS.index("eq")
    m.press("right")
    assert cfg.eq and m.value("eq") == "Flat" and m.dirty
    m.press("right")
    assert m.value("eq") == "Bass boost"
    m.press("left"), m.press("left")
    assert not cfg.eq
    m.row = m.ROWS.index("voice")
    m.press("right")
    assert cfg.sidetone == 1 and m.value("voice") == "1%"
    m.row = m.ROWS.index("surround")
    m.press("a")
    assert cfg.surround and m.value("surround") == "On"
    m.press("b")  # back to the first page, on the section it came from
    assert m.page == "main" and m.ROWS[m.row] == "go:sound"
    _open(m, "controller")
    m.row = m.ROWS.index("rumble")
    m.press("left")
    assert cfg.rumble == 0.99
    for _ in range(len(m.ROWS)):
        m.press("down")
    assert m.ROWS[m.row] == "rumble"  # wraps round


def test_menu_presets_apply_only_on_a(monkeypatch):
    cfg = tuning.Config()
    m = _menu(monkeypatch, cfg)
    _open(m, "sticks")
    m.row = m.ROWS.index("aim_preset")
    m.press("right")
    assert m.value("aim_preset").startswith("Precise") and cfg.right_same  # not yet
    m.press("a")
    assert cfg.right_same and cfg.curve == cfg.r_curve == 1.6 and m.dirty
    m.change("right_same", 1)
    assert not cfg.right_same and m.value("stick_side") == "Right stick"
    m.row = m.ROWS.index("curve")  # separate sticks now: the aiming one changes
    assert m.name("curve") == "R · Aim feel"
    m.press("right")
    assert round(cfg.r_curve, 2) == 1.61 and cfg.curve == 1.6
    m.change("stick_side", 1)
    m.press("left")
    assert cfg.curve == 1.59 and cfg.r_curve == 1.61
    m.press("b")
    _open(m, "controller")
    m.row = m.ROWS.index("btn:G2")
    m.press("right")
    assert cfg.buttons["G2"] == "A" and m.value("btn:G2") == "A"


def test_menu_makes_a_profile_for_the_running_game(monkeypatch, tmp_path):
    cfg = tuning.Config()
    m = _menu(monkeypatch, cfg)
    made = {}
    monkeypatch.setattr(quickmenu.profiles, "profiles", lambda: dict(made))
    monkeypatch.setattr(quickmenu.profiles, "steam_games", lambda: {"1091500": "Cyberpunk 2077"})
    monkeypatch.setattr(quickmenu.profiles, "save",
                        lambda c, appid, name: made.__setitem__(appid, name))
    monkeypatch.setattr(quickmenu.profiles, "active", lambda appid: tuning.CONFIG_PATH)
    monkeypatch.setattr(quickmenu.status, "choose", lambda pick: None)
    assert m.value("make_profile") == "start a game first"
    m.note["game"] = "1091500"
    assert m.value("make_profile") == "A: make one"
    m.row = m.ROWS.index("make_profile")
    m.press("a")
    assert made == {"1091500": "Cyberpunk 2077"} and "Cyberpunk" in m.message


def test_menu_saves_only_when_changed(monkeypatch):
    saved = []
    m = _menu(monkeypatch, tuning.Config())
    monkeypatch.setattr(quickmenu, "save_settings", lambda c, p: saved.append(p))
    m.save_now()
    assert saved == []
    _open(m, "controller")
    m.row = m.ROWS.index("light")
    m.press("left")
    m.save_now()
    m.save_now()
    assert saved == [tuning.CONFIG_PATH]


def _menu_session(monkeypatch, button="G1"):
    sent = []
    monkeypatch.setattr(driver, "menu_button", lambda: button)
    monkeypatch.setattr(driver, "menu_page", lambda: "main")
    monkeypatch.setattr(driver.quickmenu, "send", lambda m: sent.append(m) or True)
    s = _session_with(tuning.Config(buttons={"G1": "A"}))
    shown = []
    s.pad = type("P", (), {"show": lambda self, *a: shown.append(set(a[-1])),
                           "neutral": lambda self: shown.append("neutral")})()
    s.kbd = None
    s.many = False

    def press(buttons, now):
        st = report.State(pressed=set(buttons))
        s.take_menu_button(st, now)
        s.state = st
        s.render(now)
    return s, sent, shown, press


def test_menu_button_opens_it_and_the_game_sees_nothing(monkeypatch):
    s, sent, shown, press = _menu_session(monkeypatch)
    press({"G1"}, 0.0)
    assert sent == [{"menu": "open"}] and shown[-1] == "neutral"
    press(set(), 0.1)
    press({"DDOWN"}, 0.2)
    press({"DDOWN"}, 0.3)  # held, not yet repeating
    press({"DDOWN"}, 0.7)  # repeats after 0.4 s
    press({"A", "DDOWN"}, 0.75)
    assert [m.get("button") for m in sent[1:]] == ["down", "down", "a"]
    assert all(x == "neutral" for x in shown)
    press({"B"}, 0.8)
    assert sent[-1] == {"menu": "close"} and not s.menu_open
    press({"A"}, 0.9)
    assert "A" in shown[-1]  # the game has the controller back


def test_menu_closes_by_itself_and_with_its_button(monkeypatch):
    s, sent, shown, press = _menu_session(monkeypatch)
    press({"G1"}, 0.0)
    press(set(), 0.1)
    press({"G1"}, 0.2)  # too soon: the same press seen again (software mode sends it twice)
    assert sent[-1] == {"menu": "open"}
    press(set(), 0.3)
    press({"G1"}, 0.5)
    assert sent[-1] == {"menu": "close"}
    press(set(), 0.6)
    press({"G1"}, 1.0)
    press(set(), 1.1)
    s.render(1.0 + quickmenu.IDLE_CLOSE + 1)
    assert sent[-1] == {"menu": "close"}


def test_no_tray_no_menu(monkeypatch):
    s, sent, shown, press = _menu_session(monkeypatch)
    monkeypatch.setattr(driver.quickmenu, "send", lambda m: False)
    said = []
    monkeypatch.setattr(s, "say", lambda text: said.append(text), raising=False)
    press({"G1"}, 0.0)
    assert not getattr(s, "menu_open", False) and said
    press({"A"}, 0.1)
    assert "A" in shown[-1]


def test_menu_button_setting_round_trip(tmp_path):
    path = tmp_path / "c.toml"
    tuning.save(tuning.Config(menu_button="G1"), path)
    assert tuning.load(path).menu_button == "G1"
    path.write_text(path.read_text().replace('button = "G1"', 'button = "PROFILE"'))
    assert "quick_menu" in tuning.load(path).problems[0]


def test_menu_voice_changer_and_restart(monkeypatch):
    cfg = tuning.Config()
    m = _menu(monkeypatch, cfg)
    monkeypatch.setattr(quickmenu.micfilter, "voices_available", lambda: True)
    restarted = []
    monkeypatch.setattr(quickmenu.programs, "restart_detached", lambda: restarted.append(1))
    m.row = m.ROWS.index("changer")
    m.press("right")
    assert cfg.voice == "deep" and m.value("changer") == "Deep" and m.dirty
    m.row = m.ROWS.index("restart")
    m.press("a")
    assert not restarted and "again" in m.message
    m.press("a")
    assert restarted == [1]


def test_menu_layout_order_and_hidden_rows():
    order = {"main": ["restart", "volume"], "sticks": ["sniper", "deadzone"]}
    rows = quickmenu.page_rows("main", order, ["changer", "go:sound"])
    assert rows.index("restart") < rows.index("volume")  # the user's order
    assert "changer" not in rows and "go:sound" not in rows
    assert set(rows) | {"changer", "go:sound"} == set(quickmenu.PAGES["main"])  # nothing lost
    sticks = quickmenu.page_rows("sticks", order, [])
    assert sticks[0] == "back" and sticks.index("sniper") < sticks.index("deadzone")
    assert quickmenu.page_rows("sound", {}, list(quickmenu.PAGES["sound"])) \
        == quickmenu.PAGES["sound"]  # all hidden: shown as usual, not empty
    assert quickmenu.page_rows("main", {"main": ["nonsense"]}, []) == quickmenu.PAGES["main"]


def test_menu_layout_saved(tmp_path):
    path = tmp_path / "c.toml"
    c = tuning.Config(menu_position="custom", menu_x=0.25, menu_y=0.75, menu_size="large", menu_opacity=0.7,
                      menu_accent="#ff8800", menu_close=0, menu_hidden=["restart"],
                      menu_order={"main": ["volume", "profile"]})
    tuning.save(c, path)
    back = tuning.load(path)
    assert (back.menu_position, back.menu_x, back.menu_y, back.menu_size, back.menu_opacity, back.menu_accent,
            back.menu_close) == ("custom", 0.25, 0.75, "large", 0.7, "#ff8800", 0)
    assert back.menu_hidden == ["restart"] and back.menu_order == {"main": ["volume", "profile"]}
    tuning.save(back, path)  # a colour value isn't mistaken for a comment
    assert tuning.load(path).menu_accent == "#ff8800"
    assert path.read_text().count('accent = "#ff8800"') == 1


def test_menu_spots():
    from buff import quickmenu as o
    screen, size = (1920, 1080), (460, 500)
    a, m, pt = o.menu_spot("top_right", 0, 0, screen, size)
    assert a == o.ANCHOR_TOP | o.ANCHOR_RIGHT and pt == (1920 - 460 - o.EDGE, o.TOP_GAP)
    a, m, pt = o.menu_spot("bottom_left", 0, 0, screen, size)
    assert a == o.ANCHOR_BOTTOM | o.ANCHOR_LEFT and pt == (o.EDGE, 1080 - 500 - o.TOP_GAP)
    a, m, pt = o.menu_spot("center", 0, 0, screen, size)
    assert a == 0 and pt == (730, 290)
    a, m, pt = o.menu_spot("right", 0, 0, screen, size)
    assert a == o.ANCHOR_RIGHT and pt[1] == 290  # middle of the right side
    a, m, pt = o.menu_spot("custom", 0.5, 1.0, screen, size)
    assert a == o.ANCHOR_BOTTOM | o.ANCHOR_LEFT and m == (730, 0, 0, 0) and pt == (730, 580)
    a, m, pt = o.menu_spot("custom", 0.25, 0.2, screen, size)
    assert a == o.ANCHOR_TOP | o.ANCHOR_LEFT and m == (365, 116, 0, 0)
    for where in tuning.MENU_POSITIONS:  # always fully on screen
        _, _, (x, y) = o.menu_spot(where, 1.0, 1.0, screen, size)
        assert 0 <= x <= 1920 - 460 and 0 <= y <= 1080 - 500


def test_history_settings_and_right_stick(tmp_path):
    path = tmp_path / "c.toml"
    c = tuning.Config(history_rows=20, history_seconds=30.0, history_position="custom",
                      history_x=0.1, history_y=0.9, history_size="small",
                      history_opacity=0.5, history_right_stick=True, history_timing=False)
    tuning.save(c, path)
    back = tuning.load(path)
    assert (back.history_rows, back.history_seconds, back.history_position, back.history_x,
            back.history_y, back.history_size, back.history_opacity, back.history_right_stick,
            back.history_timing) == (20, 30.0, "custom", 0.1, 0.9, "small", 0.5, True, False)
    assert back.problems == []
    st = driver.report.State(lx=0, ly=-30000, rx=30000, ry=0)
    assert driver.input_labels(st) == {"L↑"}  # the right stick only when asked
    assert driver.input_labels(st, right_stick=True) == {"L↑", "R→"}


def test_history_button_shows_and_hides_it(monkeypatch):
    sent = []
    monkeypatch.setattr(driver, "_global", lambda key: "G5" if key == "history" else False)
    monkeypatch.setattr(driver.quickmenu, "send", lambda m: sent.append(m) or True)
    s = _session_with(tuning.Config())
    clock = iter([0.0, 0.1, 0.5, 0.6])
    monkeypatch.setattr(driver.time, "monotonic", lambda: next(clock))
    for buttons in ({"G5"}, set(), {"G5"}, set()):
        st = report.State(pressed=set(buttons))
        s.take_history_button(st)
        assert "G5" not in st.pressed  # the game never sees it
    assert sent == [{"history": "on"}, {"history": "off"}]
    assert quickmenu  # (the menu's own button closing it: test_menu_closes_by_itself...)


def test_software_mode_extra_buttons_come_from_the_command_channel(monkeypatch):
    """With Buff's light on (software mode) the controller leaves G1-G5, the paddles and
    side buttons out of the gamepad message and sends them as key messages instead."""
    import types
    from buff import control, report
    from test_driver import _session_with
    sent = []
    monkeypatch.setattr(driver.quickmenu, "send", lambda m: sent.append(m) or True)
    monkeypatch.setattr(driver, "menu_button", lambda: "G1")
    monkeypatch.setattr(driver, "menu_page", lambda: "main")
    s = _session_with(tuning.Config())
    s.decopier, s.g5_down = report.Decopier(), False
    s.pad = types.SimpleNamespace(show=lambda *a: None, neutral=lambda: None)
    s.kbd = None
    s.soft = True
    plain = bytes([report.REPORT_ID]) + (0x8 << 84).to_bytes(report.REPORT_LEN - 1, "little")
    s.last = plain
    queue = []
    s.commands.read_events = lambda: [queue.pop(0)] if queue else []

    def key_msg(*names):
        mask = sum(1 << bit for bit, n in control.SOFT_KEYS.items() if n in names)
        return bytes([control.EVENT, 0x09, control.KEYS]) + mask.to_bytes(4, "little")
    assert control.soft_keys(control.key_mask(key_msg("G1", "PADDLE_R2"))) == {"G1", "PADDLE_R2"}
    clock = {"t": 0.0}
    monkeypatch.setattr(driver.time, "monotonic", lambda: clock["t"])
    for msg in (key_msg("G1"), key_msg(), key_msg("G1"), key_msg()):
        clock["t"] += 0.3
        queue.append(msg)
        s.read_keys()
    assert sent == [{"menu": "open"}, {"menu": "close"}]


def test_own_jobs_done_by_buff_in_software_mode(monkeypatch):
    from test_driver import _session_with
    monkeypatch.setattr(driver, "menu_button", lambda: "G1")
    monkeypatch.setattr(driver, "_global", lambda key: "G5" if key == "history" else False)
    s = _session_with(tuning.Config(buttons={"G2": "none", "G3": "A"}))
    done = []
    s.audio_action = done.append
    for soft in (False, True):
        s.soft, s.own_down = soft, set()
        for pressed in ({"G2"}, set(), {"G3"}, set(), {"G4"}, set(), {"PROFILE", "G2"}, set()):
            s.own_jobs(report.State(pressed=set(pressed)))
    # hardware mode: the controller does them itself; G3 has a job in Buff; Player+G2 is Buff's
    assert done == ["audio:down", "audio:mute"]


def test_desktop_row_asks_the_driver(tmp_path, monkeypatch):
    from buff import quickmenu, status
    asked = []
    monkeypatch.setattr(status, "ask_desktop", lambda: asked.append(True))
    m = quickmenu.Menu(page_file=tmp_path / "page")
    m.note = {"connected": True, "desktop": False}
    m.row = m.ROWS.index("desktop")
    assert m.value("desktop") == "Off"
    m.press("a")
    assert asked and m.value("desktop") == "On" and "mouse" in m.message
    m.note = {"connected": False}
    m.press("a")
    assert len(asked) == 1 and m.value("desktop") == "no controller"


def test_overlay_skips_layer_shell_where_the_desktop_has_none():
    """GNOME has no layer shell: asking Qt for it there left the Quick Menu Overlay and
    pop-ups unable to appear, whenever layer-shell-qt happened to be installed."""
    from buff.quickmenu import overlay_mode
    wl = {"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}
    assert overlay_mode({**wl, "XDG_CURRENT_DESKTOP": "KDE"}, True) == "layer-shell"
    assert overlay_mode({**wl, "XDG_CURRENT_DESKTOP": "Hyprland"}, True) == "layer-shell"
    assert overlay_mode({**wl, "XDG_CURRENT_DESKTOP": "sway"}, True) == "layer-shell"
    assert overlay_mode({**wl, "XDG_CURRENT_DESKTOP": "GNOME"}, True) == "xcb"
    assert overlay_mode({**wl, "XDG_CURRENT_DESKTOP": "ubuntu:GNOME"}, True) == "xcb"
    assert overlay_mode({**wl, "XDG_CURRENT_DESKTOP": "KDE"}, False) == "xcb"
    assert overlay_mode({"WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "GNOME"}, True) == "plain"
    assert overlay_mode({"DISPLAY": ":0", "XDG_CURRENT_DESKTOP": "XFCE"}, True) == "xcb"  # X11


def test_menu_gives_the_game_its_input_back_when_the_overlay_dies(monkeypatch):
    """With the menu open the game gets no input; if the overlay crashed meanwhile, the
    game stayed without its controller until the menu's time-out, or for good with
    close_after = 0."""
    from buff import driver, quickmenu
    from buff import report
    se = driver.Session.__new__(driver.Session)
    se.menu_open, se.menu_last, se.nav_down, se.nav_next = True, 0.0, set(), {}
    se.apply_lights = lambda: None
    monkeypatch.setitem(driver._MENU, "close_after", 0)  # never closes by itself
    monkeypatch.setitem(driver._MENU, "checked", 1e18)
    alive = [True]
    monkeypatch.setattr(quickmenu, "send", lambda m, path=None: alive[0])
    st = report.State()
    assert se.menu_step(st, 10.0) is True  # the overlay answers: the menu has the input
    alive[0] = False
    assert se.menu_step(st, 12.0) is False and not se.menu_open


def test_tray_starts_a_crashed_overlay_again_but_not_forever():
    from types import SimpleNamespace
    pytest = __import__("pytest")
    tray = pytest.importorskip("buff.tray")
    t = [0.0]
    procs = []

    def launch():
        p = SimpleNamespace(code=None)
        p.poll = lambda: p.code
        p.returncode = None
        procs.append(p)
        return p
    keeper = tray.OverlayKeeper(launch=launch, clock=lambda: t[0])
    keeper._launch()
    assert not keeper.check()  # running: nothing to do
    procs[-1].code = procs[-1].returncode = 3  # another copy runs
    assert not keeper.check()
    t[0] += 10
    assert not keeper.check()  # and stays that way
    keeper._launch()  # started again by hand: two starts so far
    for _ in range(3):  # crashes
        procs[-1].code = procs[-1].returncode = 1
        t[0] += 10
        assert keeper.check()
    procs[-1].code = procs[-1].returncode = -11
    assert not keeper.check()  # fifth start in ten minutes: gives up
    assert len(procs) == 5


def test_tray_starts_an_overlay_that_was_told_to_stop_while_the_tray_stays():
    """`pkill -f buff.overlay`, or anything else that stops it on its own: the Quick
    Menu is needed, so it comes back (after a moment, in case the tray is going too)."""
    import signal
    from types import SimpleNamespace
    tray = pytest.importorskip("buff.tray")
    t = [0.0]
    procs = []

    def launch():
        p = SimpleNamespace(code=None, returncode=None)
        p.poll = lambda: p.code
        procs.append(p)
        return p
    keeper = tray.OverlayKeeper(launch=launch, clock=lambda: t[0])
    for stopped in (-signal.SIGTERM, 0):  # killed outright, or closed neatly on the signal
        keeper._launch()
        procs[-1].code = procs[-1].returncode = stopped
        assert not keeper.check()  # just now: wait, the tray may be stopping too
        t[0] += 2
        assert not keeper.check()
        t[0] += 2
        n = len(procs)
        assert keeper.check() and len(procs) == n + 1


def test_find_the_other_controllers(tmp_path, monkeypatch):
    """With two controllers on, the menu can buzz the one that isn't in your hand."""
    from buff import status
    m = quickmenu.Menu(tmp_path / "page")
    m.note = {"connected": True, "controllers": [{"player": 1, "can": {}}]}
    assert "find" not in m.ROWS  # only one: it's the one in hand
    m.note["controllers"].append({"player": 2, "can": {}})
    assert "find" in m.ROWS
    m.row = m.ROWS.index("find")
    m.press("a")
    assert status.FIND_PATH.read_text() == "others" and "other controllers" in m.message
    status.FIND_PATH.unlink()


def test_an_older_settings_file_loads_quietly_and_saves_clean(tmp_path):
    """An older Buff also drove other makes: its gyro, touchpad and Share settings are
    skipped without a complaint, and gone from the file once it's saved again."""
    path = tmp_path / "config.toml"
    path.write_text('[quick_menu]\nbutton = "TOUCH_C"\nhidden = ["restart", "go:gyro", "gyro_mode"]\n'
                    'order_gyro = ["gyro_speed"]\n'
                    '[gyro]\nmode = "mouse"\nbutton = "LT"\nspeed = 2\n'
                    '[hold]\nTOUCH_L = "A"\nG1 = "B"\n'
                    '[shift_buttons]\nSHARE = "X"\n'
                    '[buttons]\nSHARE = "key:F12"\nSWIPE_UP = "Y"\nPADDLE_L1 = "A"\n')
    c = tuning.load(path)
    assert not c.problems
    assert c.menu_button == tuning.AUTO_MENU and c.menu_hidden == ["restart"]
    assert c.buttons == {"PADDLE_L1": "A"} and c.hold == {"G1": "B"} and not c.shift_buttons
    assert "go:gyro" not in quickmenu.PAGES["main"]
    tuning.save(c, path)
    text = path.read_text()
    for gone in ("gyro", "SHARE", "TOUCH_", "SWIPE_"):
        assert gone not in text, gone
    again = tuning.load(path)
    assert not again.problems and again.buttons["PADDLE_L1"] == "A"
    assert set(again.buttons) == set(tuning.EXTRA_BUTTONS)


def test_player_assignment(monkeypatch, tmp_path):
    from unittest.mock import Mock
    from buff import status
    monkeypatch.setattr(status, "RUNTIME", tmp_path)
    monkeypatch.setattr(driver, "DESKTOP_PATH", tmp_path / "desktop")
    cfg = tuning.Config()
    menu = _menu(monkeypatch, cfg)
    players = [{"player": n, "binding": str(n), "ids": "0001:0001"} for n in (1, 2)]
    monkeypatch.setattr(status, "read", lambda: status.tidy({"controllers": players}))
    menu.player = 2
    menu.reload()
    menu.row = menu.ROWS.index("assign")
    menu.press("left")
    assert menu.value("assign") == "Swap with P1"
    assert status.take_assignment(2) is None
    menu.press("a")
    request = status.take_assignment(2)
    assert request == [1, "2", "1"]
    assert status.take_assignment(2) is None

    keys = driver.SharedKeys(Mock())
    slots = {}
    for n in (1, 2):
        slot = slots[n] = driver.Slot(n, Mock(), driver.Mixer())
        slot.binding = str(n)
        se = slot.session = _session_with(cfg)
        se.player_no, se.pad, se.kbd = n, slot.pad, keys.view(n)
        se.kbd.show({n})
        se.apply_lights = Mock()
        se.send_overlay = Mock(return_value=True)
    first, second = slots[1].session, slots[2].session
    second.menu_open = True
    args = keys, None, cfg, False
    assert driver.assign_player(slots, 2, request, *args)
    assert slots[1].session is second and slots[2].session is first
    assert second.wait_confirm_release and not second.menu_open
    for n, slot in slots.items():
        assert slot.session.pad is slot.pad and slot.session.player_no == n
        slot.pad.neutral.assert_called_once()
        slot.pad.close.assert_not_called()
        assert not keys.held[n]
    assert not driver.assign_player(slots, 2, request, *args)
    monkeypatch.setattr(driver, "make_pad", lambda *args: Mock())
    assert driver.assign_player(slots, 2, [3, slots[2].binding, None], *args)
    assert slots[3].session is first and slots[2].session is None
    assert slots[2].gone_at is None


def test_choose_voice_monitor(monkeypatch):
    cfg = tuning.Config(sidetone=100)
    m = _menu(monkeypatch, cfg)
    _open(m, "sound")
    m.row = m.ROWS.index("sidetone_via")
    m.press("a")
    assert cfg.sidetone_via == "buff" and cfg.sidetone == 20 and m.dirty
    m.press("left")
    assert cfg.sidetone_via == "controller"
    m.press("left")
    assert cfg.sidetone_via == "raw" and m.value("sidetone_via") == "Direct mic"


def test_mic_sensitivity(monkeypatch):
    cfg = tuning.Config()
    m = _menu(monkeypatch, cfg)
    monkeypatch.setattr(quickmenu.micfilter, "available", lambda: True)
    _open(m, "sound")
    m.row = m.ROWS.index("mic_sensitivity")
    m.press("right")
    assert cfg.mic_sensitivity == 0.5 and "filter" in m.message
    cfg.noise_filter = True
    m.press("right")
    assert cfg.mic_sensitivity == 0.51 and m.dirty


def test_playback_boost_bar(monkeypatch):
    menu = _menu(monkeypatch, tuning.Config())
    menu.sound = {"volume": 120}
    assert menu.value("volume") == "120% (boost)"
    assert menu.kind("volume") == ("slider", 0.8)


def test_split_preset_and_controller_settings(monkeypatch):
    cfg = tuning.Config(deadzone=.23, outer=.5)
    m = _menu(monkeypatch, cfg)
    m.change("right_same", 1)
    assert cfg.r_deadzone == .23 and cfg.r_outer == .5
    m.change("stick_side", 1)
    m.change("aim_preset", 1)
    m.use_preset("aim_preset")
    assert cfg.curve == 1.6 and cfg.r_curve == 1 and not cfg.right_same
    m.change("swap_sticks", 1)
    m.change("min_ms", 1)
    assert cfg.swap_sticks and m.value("min_ms") == "1 ms"


def test_sliders_go_faster_while_held_but_not_your_own_volume(monkeypatch):
    s, sent, _shown, press = _menu_session(monkeypatch)
    press({"G1"}, 0.0)
    press(set(), 0.1)
    for i in range(34):
        press({"DRIGHT"}, 0.2 + i * 0.13)
    steps = [m.get("steps", 1) for m in sent if m.get("button") == "right"]
    assert steps[0] == 1 and steps == sorted(steps) and set(steps) == {1, 5, 10}
    press(set(), 5.0)
    press({"DRIGHT"}, 5.1)  # let go and pressed again: one step
    assert "steps" not in sent[-1]

    cfg = tuning.Config()
    m = _menu(monkeypatch, cfg)
    moved = []
    monkeypatch.setattr(quickmenu.audio, "nudge_volume", moved.append)
    m.row = m.ROWS.index("volume")
    m.press("right", 10)
    assert moved == [1]
    _open(m, "controller")
    m.row = m.ROWS.index("rumble")
    m.press("right", 10)
    assert cfg.rumble == 1.1
    cfg.rumble = 4.97
    m.press("right", 10)
    assert cfg.rumble == 5.0  # stops at the end
    m.row = m.ROWS.index("btn:PADDLE_L1")
    m.press("right", 10)  # a choice goes one at a time
    first = cfg.buttons["PADDLE_L1"]
    assert first == [t for t, _ in tuning.TARGET_NAMES][1]


def test_the_button_that_opens_the_menu_cant_be_given_away(monkeypatch):
    cfg = tuning.Config()  # "auto": the driver says which button it chose
    m = _menu(monkeypatch, cfg)
    m.shortcut = "G1"
    _open(m, "controller")
    assert m.value("btn:G1") == "opens this menu"
    m.row = m.ROWS.index("btn:G1")
    m.press("right")
    assert cfg.buttons.get("G1", "none") == "none" and not m.dirty


def test_a_missing_plugin_is_said_not_switched_on(monkeypatch):
    cfg = tuning.Config()
    m = _menu(monkeypatch, cfg)
    monkeypatch.setattr(quickmenu.eq, "plugin", lambda _name: None)
    _open(m, "sound")
    for row in ("noise", "night"):
        m.row = m.ROWS.index(row)
        m.press("a")
        assert "install" in m.message and not m.dirty
    assert not cfg.noise_filter and not cfg.night


def test_game_and_chat_volumes_move_on_their_own(monkeypatch):
    cfg = tuning.Config(volume=80)
    m = _menu(monkeypatch, cfg)
    now, moved = {"game": (100, False), "chat": (60, True)}, []
    monkeypatch.setattr(quickmenu.audio, "app_volumes", lambda: now)
    monkeypatch.setattr(quickmenu.audio, "nudge_app_volume", lambda kind, d: moved.append((kind, d)))
    monkeypatch.setattr(quickmenu.audio, "nudge_volume", lambda d: pytest.fail("moved the main volume"))
    m.read_sound()
    assert m.value("game_volume") == "100%" and m.kind("game_volume") == ("slider", 1.0)
    assert m.value("chat_volume") == "60% (muted)" and m.kind("chat_volume") == ("slider", 0.6)
    m.row = m.ROWS.index("chat_volume")
    m.press("left", 10)  # one step at a time, as the main volume
    m.row = m.ROWS.index("game_volume")
    m.press("right")
    assert moved == [("chat", -1), ("game", 1)] and not m.message and not m.dirty
    now = {"game": None, "chat": None}
    m.read_sound()
    assert m.value("game_volume") == "not playing"
    m.press("right")
    assert "No game" in m.message
