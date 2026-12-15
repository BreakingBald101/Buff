"""A PlayStation pad's touchpad click (left, middle, right) and the gyro of PlayStation and
Switch Pro pads: found beside the pad, read, and turned into presses and aiming."""
import os

import pytest

from buff import generic, report, tuning
from test_generic import PAD_KEYS, PretendPad, pretend_sys

RX, RY, RZ = generic.ABS_RX, generic.ABS_RY, generic.ABS_RZ
EV_SYN, EV_KEY, EV_ABS = 0, 1, 3


def words(bits):
    return " ".join(f"{(sum(1 << (b - 64 * w) for b in bits if 64 * w <= b < 64 * (w + 1))):x}"
                    for w in reversed(range(max(bits, default=0) // 64 + 1)))


def add_device(root, n, where, name, keys, axes, props):
    d = root / "devices" / where
    (d / "capabilities").mkdir(parents=True)
    (d / "name").write_text(name + "\n")
    (d / "capabilities" / "key").write_text(words(keys) + "\n")
    (d / "capabilities" / "abs").write_text(words(axes) + "\n")
    (d / "properties").write_text(words(props) + "\n")
    ev = root / "class" / "input" / f"event{n}"
    ev.mkdir()
    os.symlink(d, ev / "device")


def test_the_touchpad_and_motion_sensors_are_found_beside_their_pad(tmp_path, monkeypatch):
    root = pretend_sys(tmp_path, monkeypatch)
    hid = "virtual/misc/uhid/0005:054C:09CC.0003"  # the Bluetooth PS4 pad's parent
    add_device(root, 8, f"{hid}/input/input14", "Wireless Controller Touchpad",
               {generic.BTN_LEFT, 0x145}, {0, 1, generic.ABS_MT_POSITION_X, 0x36, 0x39},
               {generic.PROP_BUTTONPAD})
    add_device(root, 9, f"{hid}/input/input15", "Wireless Controller Motion Sensors",
               set(), {0, 1, 2, RX, RY, RZ}, {generic.PROP_ACCELEROMETER})
    assert generic.siblings("/dev/input/event4") == {"touchpad": "/dev/input/event8",
                                                      "motion": "/dev/input/event9"}
    assert generic.siblings("/dev/input/event3") == {}  # the Xbox pad has neither
    assert generic.siblings("/dev/input/event5") == {}  # Buff's own pad: programs' devices
    # and neither is ever taken for a gamepad of its own
    assert {m.node for m in generic.find()} == {"/dev/input/event3", "/dev/input/event4"}


def test_a_touchpad_click_is_left_middle_or_right_by_the_finger():
    t = generic.Touch(generic.ABS_X, 0, 1919)
    assert t.event(EV_ABS, generic.ABS_X, 100) is False
    assert t.event(EV_KEY, generic.BTN_LEFT, 1) and t.pressed() == {"TOUCH_L"}
    t.event(EV_ABS, generic.ABS_X, 1800)  # the finger slides while pressed: still left
    assert t.pressed() == {"TOUCH_L"}
    assert t.event(EV_KEY, generic.BTN_LEFT, 0) and t.pressed() == set()
    t.event(EV_KEY, generic.BTN_LEFT, 1)
    assert t.pressed() == {"TOUCH_R"}
    t.event(EV_KEY, generic.BTN_LEFT, 0)
    t.event(EV_ABS, generic.ABS_X, 960)
    t.event(EV_KEY, generic.BTN_LEFT, 1)
    assert t.pressed() == {"TOUCH_C"}
    assert generic.Touch(generic.ABS_X, 0, 1919).zone() == "TOUCH_C"  # no finger seen yet


def report_rates(m, now, rx=0, ry=0, rz=0):
    for code, v in ((RX, rx), (RY, ry), (RZ, rz)):
        m.event(EV_ABS, code, v, now)
    return m.event(EV_SYN, 0, 0, now)


def test_the_gyro_gives_turning_speeds_and_how_far_it_turned():
    m = generic.Motion({RX: 1024, RY: 1024, RZ: 1024})
    t = 0.0
    for _ in range(11):  # 0.1 s turning right at 90 degrees a second (a turn about -y)
        assert report_rates(m, t, ry=-90 * 1024)
        t += 0.01
    assert m.rate == pytest.approx((90.0, 0.0))
    right, up = m.take_turn()
    assert right == pytest.approx(9.0) and up == 0
    assert m.take_turn() == (0.0, 0.0)
    report_rates(m, t, rx=30 * 1024)
    assert m.rate == pytest.approx((0.0, 30.0))  # tilting up
    report_rates(m, t + 0.01, rx=200)  # under a fifth of a degree a second: noise
    assert m.rate == (0.0, 0.0)


def test_the_gyro_learns_its_zero_while_lying_still():
    m = generic.Motion({RX: 1024, RY: 1024, RZ: 0})  # (no stated resolution: a guess)
    t = 0.0
    while t < 2.0:  # a resting sensor that reads a little off zero (1.2 degrees a second)
        report_rates(m, t, rx=1229, ry=-1229)
        t += 0.01
    assert m.bias[RX] == pytest.approx(1229) and m.bias[RY] == pytest.approx(-1229)
    report_rates(m, t, rx=1229 + 20 * 1024, ry=-1229)
    assert m.rate == pytest.approx((0.0, 20.0))  # measured from the learnt zero


def test_turning_slowly_and_steadily_isnt_mistaken_for_resting():
    m = generic.Motion({RX: 1024, RY: 1024, RZ: 1024})
    t = 0.0
    while t < 3.0:
        report_rates(m, t, ry=-5 * 1024)  # 5 degrees a second, above the resting speed
        t += 0.01
    assert m.bias[RY] == 0 and m.rate[0] == pytest.approx(5.0)


def test_gyro_settings():
    c = tuning.Config()
    assert not tuning.gyro_on(set(), 0, 0, c)  # off unless asked
    c.gyro_mode = "stick"
    assert tuning.gyro_on(set(), 0, 0, c)
    c.gyro_button = "LT"
    assert not tuning.gyro_on(set(), 100, 0, c) and tuning.gyro_on(set(), 800, 0, c)
    c.gyro_button = "PADDLE_L1"
    assert tuning.gyro_on({"PADDLE_L1"}, 0, 0, c) and not tuning.gyro_on({"A"}, 0, 0, c)
    # 60 degrees a second right is half a push at speed 1; tilting up pushes the stick up
    assert tuning.gyro_stick(0, 0, 60, 0, c) == (16383, 0)
    assert tuning.gyro_stick(0, 0, 0, 60, c) == (0, -16383)
    assert tuning.gyro_stick(30000, 0, 600, 0, c) == (32767, 0)  # (never past the edge)
    c.gyro_invert_x = True
    assert tuning.gyro_stick(0, 0, 60, 0, c)[0] < 0
    c.gyro_invert_x, c.anti = False, 0.2  # past the game's dead zone, like the stick
    assert tuning.gyro_stick(0, 0, 1, 0, c)[0] > 0.2 * 32767
    assert tuning.gyro_mouse(1.0, 1.0, c) == (30.0, -30.0)  # up is the mouse going up


def test_gyro_settings_are_saved(tmp_path):
    c = tuning.Config(gyro_mode="mouse", gyro_button="LT", gyro_speed=2.5, gyro_invert_y=True)
    c.buttons["TOUCH_C"] = "VIEW"
    path = tmp_path / "c.toml"
    path.write_text(tuning.render(c))
    back = tuning.load(path)
    assert not back.problems
    assert (back.gyro_mode, back.gyro_button, back.gyro_speed, back.gyro_invert_y) == \
        ("mouse", "LT", 2.5, True)
    assert back.buttons["TOUCH_C"] == "VIEW"
    path.write_text('[gyro]\nmode = "spin"\nbutton = "nope"\nspeed = 9\n')
    bad = tuning.load(path)
    assert (bad.gyro_mode, bad.gyro_button, bad.gyro_speed) == ("off", "always", 1.0)
    assert len(bad.problems) == 3


class PretendSide(PretendPad):
    """A pad's touchpad or motion sensors."""
    def __init__(self, node, axes):
        super().__init__(node)
        from evdev import AbsInfo
        self.abs = {c: AbsInfo(0, lo, hi, 0, 0, res) for c, (lo, hi, res) in axes.items()}

    def capabilities(self, absinfo=True):
        return {3: sorted(self.abs.items())}


def test_a_whole_ps4_session_with_touchpad_and_gyro(monkeypatch):
    import evdev
    from evdev import ecodes as E
    from buff import driver, extras
    from buff.pad import VirtualKeyboard, VirtualPad
    from test_driver import FakeUI
    sides = {"/dev/input/event8": {0: (0, 1919, 0), generic.ABS_MT_POSITION_X: (0, 1919, 0)},
             "/dev/input/event9": {RX: (-32768, 32767, 1024), RY: (-32768, 32767, 1024),
                                   RZ: (-32768, 32767, 1024)}}
    made = {}

    def open_device(node):
        made[node] = PretendSide(node, sides[node]) if node in sides else PretendPad(node)
        return made[node]
    monkeypatch.setattr(evdev, "InputDevice", open_device)
    monkeypatch.setattr(generic, "driver_of", lambda node: "playstation")
    monkeypatch.setattr(generic, "siblings", lambda node: {"touchpad": "/dev/input/event8",
                                                          "motion": "/dev/input/event9"})
    monkeypatch.setattr(generic, "battery_supply", lambda node: None)
    monkeypatch.setattr(driver, "menu_button", lambda: "none")
    cfg = tuning.Config(gyro_mode="stick")
    cfg.buttons["TOUCH_R"] = "VIEW"
    pad = VirtualPad(FakeUI())
    se = driver.GenericSession("/dev/input/event4", pad, cfg, VirtualKeyboard(FakeUI()),
                               extras.VirtualMouse(FakeUI()))
    touch, motion = made["/dev/input/event8"], made["/dev/input/event9"]
    assert touch.grabbed and motion.grabbed  # the desktop no longer takes it for a mouse pad
    assert len(se.fds()) == 3
    found = se.capabilities()
    assert "gyro" in found["features"] and {"TOUCH_L", "TOUCH_C", "TOUCH_R"} <= set(found["buttons"])

    def held():
        down = {}
        for t, c, v in pad.ui.events:
            if t == E.EV_KEY:
                down[c] = v
        return {c for c, v in down.items() if v}

    def right_x():
        xs = [v for t, c, v in pad.ui.events if t == E.EV_ABS and c == E.ABS_RX]
        return xs[-1] if xs else 0

    se.read()  # (nothing yet)
    se.take(report.State())
    touch.send((EV_ABS, 0, 1700), (EV_KEY, generic.BTN_LEFT, 1))
    se.read_side(touch.fd)
    assert E.BTN_SELECT in held()  # the right of the touchpad is set to View
    touch.send((EV_KEY, generic.BTN_LEFT, 0))
    se.read_side(touch.fd)
    assert E.BTN_SELECT not in held()
    motion.send((EV_ABS, RY, -60 * 1024))  # turning right at 60 degrees a second
    se.read_side(motion.fd)
    assert right_x() > 10000  # the aim moves right without any button changing
    se.gyro_drawn = 0.0
    motion.send((EV_ABS, RY, 0))
    se.read_side(motion.fd)
    assert right_x() == 0  # and stops
    se.close(wait=False)
    assert not touch.grabbed and touch.closed and not motion.grabbed and motion.closed


def test_a_pad_whose_sensors_cant_be_opened_still_works(monkeypatch):
    import evdev
    from buff import driver, extras
    from buff.pad import VirtualKeyboard, VirtualPad
    from test_driver import FakeUI

    def open_device(node):
        if node != "/dev/input/event4":
            raise PermissionError(13, "Permission denied")
        return PretendPad(node)
    monkeypatch.setattr(evdev, "InputDevice", open_device)
    monkeypatch.setattr(generic, "driver_of", lambda node: "playstation")
    monkeypatch.setattr(generic, "siblings", lambda node: {"touchpad": "/dev/input/event8"})
    monkeypatch.setattr(generic, "battery_supply", lambda node: None)
    se = driver.GenericSession("/dev/input/event4", VirtualPad(FakeUI()), tuning.Config(),
                               VirtualKeyboard(FakeUI()), extras.VirtualMouse(FakeUI()))
    assert se.touch is None and se.fds() == [se.fd]
    assert "TOUCH_L" not in se.capabilities()["buttons"]
    se.close(wait=False)


def test_the_app_hears_the_gyro(tmp_path):
    import socket
    from buff import livefeed
    feed = livefeed.Feed(tmp_path)
    app = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    app.bind(str(tmp_path / "buff-live-gyro.sock"))
    assert feed.wanted(1.0)
    feed.gyro(1, (12.34, -5.0))
    data = app.recv(4096)
    assert livefeed.parse_gyro(data) == (12.3, -5.0)
    assert livefeed.parse(data) is None  # not taken for buttons
    feed.gyro(1, (99.0, 0.0))  # too soon after: skipped (the app needs few)
    app.setblocking(False)
    with pytest.raises(BlockingIOError):
        app.recv(4096)
    assert livefeed.parse_gyro(b'{"gyro": [1e9, "x"]}') is None
    app.close()



# ---- an Xbox pad's Share button under xpadneo (Bluetooth) --------------------------------

def test_xpadneos_keyboard_device_is_found_for_the_share_button(tmp_path, monkeypatch):
    root = pretend_sys(tmp_path, monkeypatch)
    hid = "virtual/misc/uhid/0005:045E:0B13.008D"
    add_device(root, 10, f"{hid}/input/input20", "Xbox Wireless Controller", PAD_KEYS, {0, 1, 2, 3, 4, 5}, set())
    add_device(root, 11, f"{hid}/input/input21", "Xbox Wireless Controller Keyboard",
               {1, 28, generic.XPADNEO_SHARE, 103, 105, 106, 108}, set(), set())
    add_device(root, 12, f"{hid}/input/input22", "Xbox Wireless Controller Consumer Control",
               {632}, set(), set())
    assert generic.siblings("/dev/input/event10") == {"keys": "/dev/input/event11"}


def test_the_share_key():
    k = generic.ShareKey()
    assert not k.event(EV_KEY, 1, 1)  # (Esc: xpadneo's mouse mode, not Share)
    assert k.event(EV_KEY, generic.XPADNEO_SHARE, 1) and k.pressed() == {"SHARE"}
    assert not k.event(EV_KEY, generic.XPADNEO_SHARE, 2)  # (held: repeats change nothing)
    assert k.event(EV_KEY, generic.XPADNEO_SHARE, 0) and k.pressed() == set()


def test_the_rule_lets_buff_read_an_xbox_pads_share_button(tmp_path):
    text = generic.pads_rule_text({"045e:0b13": True, "054c:09cc": True})
    share = [line for line in text.splitlines() if 'TAG+="uaccess"' in line]
    assert share == ['SUBSYSTEM=="input", KERNEL=="event*", ATTRS{id/vendor}=="045e", '
                     'ATTRS{id/product}=="0b13", ATTRS{name}=="* Keyboard", TAG+="uaccess"']  # Xbox only
    rule = tmp_path / "72-buff-pads.rules"
    rule.write_text(generic.pads_rule_text({"045e:0b13": True}).replace("\n# Buff's pad, and", "\n# Buff's pad,", 1))
    assert not generic.pads_rule_current({"045e:0b13": True}, str(rule))  # an older rule: offered again
    rule.write_text(generic.pads_rule_text({"045e:0b13": True}))
    assert generic.pads_rule_current({"045e:0b13": True}, str(rule))
    assert generic.pads_rule_current({}, str(tmp_path / "none.rules"))  # none wanted, none there


def xbox_session(monkeypatch, keys_open: bool):
    import evdev
    from buff import driver, extras
    from buff.pad import VirtualKeyboard, VirtualPad
    from test_driver import FakeUI
    made = {}

    def open_device(node):
        if node == "/dev/input/event11":
            if not keys_open:
                raise PermissionError(13, "Permission denied")
            made[node] = PretendSide(node, {})
        else:
            made[node] = PretendPad(node)
        return made[node]
    monkeypatch.setattr(evdev, "InputDevice", open_device)
    monkeypatch.setattr(generic, "driver_of", lambda node: "xpadneo")
    monkeypatch.setattr(generic, "siblings", lambda node: {"keys": "/dev/input/event11"})
    monkeypatch.setattr(generic, "battery_supply", lambda node: None)
    monkeypatch.setattr(driver, "menu_button", lambda: "none")
    cfg = tuning.Config()
    cfg.buttons["SHARE"] = "key:F12"  # (Steam's screenshot key, as xpadneo would have sent)
    pad = VirtualPad(FakeUI())
    kbd = VirtualKeyboard(FakeUI())
    se = driver.GenericSession("/dev/input/event10", pad, cfg, kbd, extras.VirtualMouse(FakeUI()))
    return se, made, kbd


def test_share_on_bluetooth_works_once_buff_may_read_it(monkeypatch):
    from evdev import ecodes as E
    se, made, kbd = xbox_session(monkeypatch, keys_open=True)
    keys = made["/dev/input/event11"]
    assert keys.grabbed  # the desktop no longer gets xpadneo's F12 as well
    found = se.capabilities()
    assert "SHARE" in found["buttons"] and "share_locked" not in found["features"]
    se.take(report.State())
    keys.send((EV_KEY, generic.XPADNEO_SHARE, 1))
    se.read_side(keys.fd)
    assert (E.EV_KEY, E.KEY_F12, 1) in kbd.ui.events  # Share did what it's set to
    se.close(wait=False)
    assert not keys.grabbed and keys.closed


def test_share_buff_may_not_read_yet_is_shown_as_such(monkeypatch):
    se, _made, _kbd = xbox_session(monkeypatch, keys_open=False)
    found = se.capabilities()
    assert "SHARE" in found["buttons"] and "share_locked" in found["features"]
    assert se.fds() == [se.fd]
    se.close(wait=False)


def test_switching_a_bluetooth_pad_off(monkeypatch):
    import shutil
    import subprocess
    assert generic.bluetooth_address("f4:6a:d7:ff:e3:f0", generic.BUS_BLUETOOTH) == "F4:6A:D7:FF:E3:F0"
    assert generic.bluetooth_address("f4:6a:d7:ff:e3:f0", 3) is None  # USB: stays on (powered)
    assert generic.bluetooth_address("", generic.BUS_BLUETOOTH) is None
    assert generic.bluetooth_address("x; rm -rf ~", generic.BUS_BLUETOOTH) is None
    se, _made, _kbd = xbox_session(monkeypatch, keys_open=False)
    ran = []
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: ran.append(cmd))
    assert not se.power_off(0.0)  # (the pretend pad is on USB)
    se.bt_address = "F4:6A:D7:FF:E3:F0"
    assert se.power_off(0.0)
    assert ran == [["bluetoothctl", "disconnect", "F4:6A:D7:FF:E3:F0"]]
    assert "switch_off" in se.capabilities()["features"]
    se.close(wait=False)
