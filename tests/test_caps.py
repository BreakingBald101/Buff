"""The app, tray and Quick Menu offer only what the connected controller can do."""
import os
import types

from buff import caps, quickmenu, status, tuning
from test_driver import v2_decoder

V2 = types.SimpleNamespace(vendor=0x1B1C, product=0x3A08)
BARE = {"buttons": sorted(["A", "B", "X", "Y", "LB", "RB", "VIEW", "MENU", "LS", "RS", "HOME",
                           "DUP", "DDOWN", "DLEFT", "DRIGHT"]), "features": ["rumble"]}


def test_the_envision_pro_v2_can_do_everything():
    found = caps.of_session(v2_decoder(), object(), object(), V2, True)
    others = {"SHARE", "TOUCH_L", "TOUCH_C", "TOUCH_R"}  # (other makes' only)
    assert set(tuning.EXTRA_BUTTONS) - others <= set(found["buttons"])
    assert not others & set(found["buttons"])
    assert {"A", "HOME", "DUP"} <= set(found["buttons"])
    assert found["features"] == sorted(set(caps.FEATURES) - {"gyro"})  # (no motion sensors)


def test_without_its_channels_it_says_so():
    found = caps.of_session(v2_decoder(), None, None, types.SimpleNamespace(vendor=1, product=2), False)
    assert found["features"] == []
    assert caps.why_not(found, "lights") == caps.FEATURES["lights"]
    assert caps.why_not(found, "") == ""


def test_not_known_means_offer_everything():
    assert caps.can(None, "lights") and caps.has(None, "PADDLE_L1")
    assert caps.can(BARE, "") and caps.can(BARE, "rumble") and not caps.can(BARE, "lights")
    assert not caps.has(BARE, "G1")


def test_several_controllers_offer_what_any_of_them_can():
    note = {"controllers": [{"can": BARE}, {"can": {"buttons": ["G1"], "features": ["lights"]}},
                            {"no": "can"}]}
    both = caps.combined(note)
    assert "G1" in both["buttons"] and "A" in both["buttons"]
    assert both["features"] == ["lights", "rumble"]
    assert caps.combined({"controllers": []}) is None
    assert caps.combined({}) is None


def test_the_last_controller_is_remembered_for_when_it_is_off(tmp_path, monkeypatch):
    monkeypatch.setattr(caps, "LAST", tmp_path / "last.json")
    monkeypatch.setattr(caps.remember, "__defaults__", (tmp_path / "last.json",))
    monkeypatch.setattr(caps.last, "__defaults__", (tmp_path / "last.json",))
    assert caps.current({}) is None  # never seen one: offer everything
    assert caps.current({"controllers": [{"can": BARE}]}) == BARE
    assert caps.current({}) == BARE  # switched off: still the same controller
    (tmp_path / "last.json").write_text("[damaged")
    assert caps.current({}) is None


def test_a_sound_card_on_the_same_usb_device_is_a_headset_jack(tmp_path, monkeypatch):
    usb = tmp_path / "devices" / "usb5" / "5-4"
    (usb / "5-4:1.3" / "0003:1B1C:3A08.0001").mkdir(parents=True)
    (usb / "5-4:1.0").mkdir()
    (tmp_path / "class" / "sound" / "card5").mkdir(parents=True)
    os.symlink(usb / "5-4:1.0", tmp_path / "class" / "sound" / "card5" / "device")
    from buff import device
    monkeypatch.setattr(device, "_usb_parent", lambda node: str(usb))
    assert caps.has_sound("/dev/hidraw5", root=str(tmp_path / "class"))
    monkeypatch.setattr(device, "_usb_parent", lambda node: str(tmp_path / "devices" / "usb5" / "5-9"))
    assert not caps.has_sound("/dev/hidraw5", root=str(tmp_path / "class"))


def test_the_status_note_keeps_it_and_drops_a_damaged_one():
    note = status.tidy({"controllers": [{"player": 1, "can": BARE}, {"player": 2, "can": {"buttons": 3}}]})
    assert note["controllers"][0]["can"] == BARE
    assert "can" not in note["controllers"][1]


def test_the_quick_menu_leaves_out_what_the_controller_cannot_use(tmp_path):
    m = quickmenu.Menu(page_file=tmp_path / "page")
    m.note = {"controllers": [{"can": BARE}]}
    main = m.rows("main")
    assert "volume" in main and "mic" not in main  # (volume: of whatever is in use)
    assert set(m.rows("sound")) - {"back"} <= {"eq", "surround", "night"}  # (they work on any output)
    assert "go:sticks" in main and "go:controller" in main  # rumble is still there
    ctl = m.rows("controller")
    assert not any(r.startswith("btn:") for r in ctl) and "paddle_preset" not in ctl
    assert "light" not in ctl and "rumble" in ctl
    m.note = {}  # no controller known: everything
    assert "btn:G1" in m.rows("controller") and "volume" in m.rows("main")


def test_the_menu_row_stays_in_range_when_rows_go(tmp_path):
    m = quickmenu.Menu(page_file=tmp_path / "page")
    m.go("controller")
    m.row = len(m.ROWS) - 1
    m.note = {"controllers": [{"can": BARE}]}
    m.press("down")  # mustn't raise


def test_damaged_capabilities_in_the_note_are_passed_over():
    note = {"controllers": [{"connection": "wired", "ids": None,
                             "can": {"buttons": ["A", {"a": 1}, 7], "features": [None, "rumble"]}}]}
    assert caps.combined(note) == {"buttons": ["A"], "features": ["rumble"]}


def test_controllers_seen_are_remembered_until_forgotten(tmp_path):
    path = tmp_path / "seen.json"
    xbox = {"player": 2, "name": "Xbox controller", "ids": "045e:0b13", "connection": "wireless",
            "can": {"family": "xbox", "buttons": ["A"], "features": []}}
    caps.note_seen([xbox, {"name": "off one", "ids": "1:2", "connection": None}, "junk"], path)
    assert caps.seen(path) == {"045e:0b13": {"name": "Xbox controller", "can": xbox["can"]}}
    stamp = path.stat().st_mtime_ns
    caps.note_seen([xbox], path)
    assert path.stat().st_mtime_ns == stamp  # nothing new: not written again
    caps.forget_seen("045e:0b13", path)
    assert caps.seen(path) == {}
    path.write_text('{"a": 5, "b": {"name": 3}, "c": {"name": "ok"}}')  # damaged: the good kept
    assert caps.seen(path) == {"c": {"name": "ok"}}
