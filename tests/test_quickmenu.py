import json
import socket

from buff import driver, quickmenu, report, tuning

from test_driver import _session_with


def test_send_reaches_a_listener_and_says_when_none(tmp_path):
    path = tmp_path / "m.sock"
    assert not quickmenu.send({"menu": "open"}, path)
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
        s.bind(str(path))
        assert quickmenu.send({"menu": "open"}, path)
        assert json.loads(s.recv(100)) == {"menu": "open"}


def _menu(monkeypatch, cfg):
    monkeypatch.setattr(quickmenu.status, "read", lambda: {"profile": None})
    monkeypatch.setattr(quickmenu.tuning, "load", lambda path: cfg)
    monkeypatch.setattr(quickmenu.audio, "sink", lambda: None)
    monkeypatch.setattr(quickmenu.audio, "source", lambda: None)
    return quickmenu.Menu()


def test_menu_rows_change_settings(monkeypatch):
    cfg = tuning.Config()
    m = _menu(monkeypatch, cfg)
    assert m.value("volume") == "no headset" and m.value("eq") == "Off"
    m.row = m.ROWS.index("eq")
    m.press("right")
    assert cfg.eq and m.value("eq") == "Flat" and m.dirty
    m.press("right")
    assert m.value("eq") == "Bass boost"
    m.press("left"), m.press("left")
    assert not cfg.eq
    m.row = m.ROWS.index("rumble")
    m.press("left")
    assert cfg.rumble == 0.75
    m.row = m.ROWS.index("voice")
    m.press("right")
    assert cfg.sidetone == 10 and m.value("voice") == "10%"
    m.press("up"), m.press("up"), m.press("up")
    assert m.ROWS[m.row] == "eq"
    m.row = m.ROWS.index("surround")
    m.press("a")
    assert cfg.surround and m.value("surround") == "On"
    for _ in range(len(m.ROWS)):
        m.press("down")
    assert m.ROWS[m.row] == "surround"  # wraps round


def test_menu_saves_only_when_changed(monkeypatch):
    saved = []
    m = _menu(monkeypatch, tuning.Config())
    monkeypatch.setattr(quickmenu, "save_settings", lambda c, p: saved.append(p))
    m.save_now()
    assert saved == []
    m.row = m.ROWS.index("light")
    m.press("left")
    m.save_now()
    m.save_now()
    assert saved == [tuning.CONFIG_PATH]


def _menu_session(monkeypatch, button="G1"):
    sent = []
    monkeypatch.setattr(driver, "menu_button", lambda: button)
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
    press({"G1"}, 0.2)
    assert sent[-1] == {"menu": "close"}
    press(set(), 0.3)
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
