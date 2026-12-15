"""Other makes of gamepad (Xbox, PlayStation, Switch Pro…), read through Linux's input
device. Everything here uses pretend devices and a pretend /sys."""
import os

import pytest

from buff import generic, report, tuning

# Linux's codes
A, B, X_CODE, Y_CODE = 0x130, 0x131, 0x133, 0x134
LB, RB, SELECT, START, MODE, THUMBL, THUMBR = 0x136, 0x137, 0x13A, 0x13B, 0x13C, 0x13D, 0x13E
PAD_KEYS = {A, B, X_CODE, Y_CODE, LB, RB, SELECT, START, MODE, THUMBL, THUMBR}
XBOX_AXES = {0: (-32768, 32767), 1: (-32768, 32767), 3: (-32768, 32767), 4: (-32768, 32767),
             2: (0, 1023), 5: (0, 1023), 0x10: (-1, 1), 0x11: (-1, 1)}
PS_AXES = {0: (0, 255), 1: (0, 255), 3: (0, 255), 4: (0, 255), 2: (0, 255), 5: (0, 255),
           0x10: (-1, 1), 0x11: (-1, 1)}


def snapshot(d, *events):
    st = None
    for etype, code, value in events:
        st = d.event(etype, code, value) or st
    return d.event(generic.EV_SYN, generic.SYN_REPORT, 0)


def test_xbox_pads_send_x_on_the_code_others_use_for_the_top_button():
    xbox = generic.decoder_for(PAD_KEYS, XBOX_AXES, "xpad")
    ps = generic.decoder_for(PAD_KEYS, PS_AXES, "playstation")
    assert xbox.buttons[X_CODE] == "X" and xbox.buttons[Y_CODE] == "Y"
    assert ps.buttons[X_CODE] == "Y" and ps.buttons[Y_CODE] == "X"  # triangle on top, square left
    assert {"A", "B", "X", "Y", "LB", "RB", "VIEW", "MENU", "HOME", "LS", "RS", "DUP"} <= set(xbox.names())


def test_sticks_and_triggers_are_scaled_from_any_range():
    ps = generic.decoder_for(PAD_KEYS, PS_AXES, "playstation")
    st = snapshot(ps, (3, 0, 0), (3, 1, 255), (3, 3, 128), (3, 2, 255), (3, 5, 0))
    assert st.lx == -32768 and st.ly == 32767
    assert abs(st.rx) < 200  # centred
    assert st.lt == 1023 and st.rt == 0
    xbox = generic.decoder_for(PAD_KEYS, XBOX_AXES, "xpad")
    st = snapshot(xbox, (3, 0, 32767), (3, 2, 512))
    assert st.lx == 32767 and 500 < st.lt < 520


def test_the_old_sony_driver_had_a_ps4_pads_right_stick_on_z():
    # Linux before 5.12: a PS4 pad on hid-sony. hid-sony's PS3 pads are standard (its
    # sixaxis_absmap puts the right stick on RX/RY).
    old = generic.decoder_for(PAD_KEYS, PS_AXES, "sony", product=0x09CC)
    assert old.sticks[2] == ("RX", 1) and old.triggers[3] == "LT"
    ps3 = generic.decoder_for(PAD_KEYS, PS_AXES, "sony", product=0x0268)
    assert ps3.sticks[3] == ("RX", 1) and ps3.triggers[2] == "LT"


@pytest.mark.parametrize("driver", ["xpad", "microsoft", "xpadneo"])
def test_xbox_pads_keep_xbox_letters_over_usb_and_bluetooth(driver):
    d = generic.decoder_for(PAD_KEYS, XBOX_AXES, driver)
    assert d.buttons[X_CODE] == "X" and d.buttons[Y_CODE] == "Y"


def test_a_switch_pro_pad_by_position_with_capture():
    # hid-nintendo: B (bottom) is BTN_SOUTH, X (top) BTN_NORTH, ZL/ZR on/off, Capture BTN_Z
    keys = PAD_KEYS | {0x135, 0x138, 0x139}
    d = generic.decoder_for(keys, {0: (-32767, 32767), 1: (-32767, 32767), 3: (-32767, 32767),
                                   4: (-32767, 32767), 0x10: (-1, 1), 0x11: (-1, 1)}, "nintendo")
    assert d.buttons[0x130] == "A" and d.buttons[X_CODE] == "Y"  # where Xbox's A and Y sit
    assert d.buttons[0x135] == "SHARE" and d.buttons[0x138] == "LT"
    st = snapshot(d, (1, 0x139, 1), (3, 3, 32767))
    assert st.rt == 1023 and st.rx == 32767


def test_the_xbox_share_button_is_an_extra():
    d = generic.decoder_for(PAD_KEYS | {167}, XBOX_AXES, "xpad")
    assert "SHARE" in d.names()


def test_the_hat_is_the_d_pad_and_buttons_come_and_go():
    d = generic.decoder_for(PAD_KEYS, XBOX_AXES, "xpad")
    st = snapshot(d, (1, A, 1), (3, 0x10, -1), (3, 0x11, 1))
    assert st.pressed == {"A", "DLEFT", "DDOWN"}
    st = snapshot(d, (1, A, 0), (3, 0x10, 0))
    assert st.pressed == {"DDOWN"}


def test_digital_triggers_count_as_full_pulls():
    d = generic.decoder_for(PAD_KEYS | {0x138, 0x139}, {0: (-1, 1), 1: (-1, 1)}, "nintendo")
    st = snapshot(d, (1, 0x138, 1))
    assert st.lt == 1023 and "LT" not in st.pressed


def test_elite_paddles_are_the_extra_buttons():
    d = generic.decoder_for(PAD_KEYS | {0x224, 0x225, 0x226, 0x227}, XBOX_AXES, "xpad")
    assert {"PADDLE_L1", "PADDLE_R1", "PADDLE_L2", "PADDLE_R2"} <= set(d.names())


def teach(answers, extras=()):
    """Run the layout check's own steps with these hits (by step id), and save as it does."""
    from buff import mapping
    se = mapping.Session()
    for step in mapping.STEPS:
        kind, result = answers[step.id], None
        result = se.offer(kind)
        assert result[0] == "ok", (step.id, result)
    for hit in extras:
        assert se.offer(hit)[0] == "ok"
    ranges = {c: (0, 255) for c in range(6)} | {0x10: (-1, 1), 0x11: (-1, 1)}
    return mapping.to_map(se, {"vendor": "2dc8", "product": "6001"}, ranges)


def a_cheap_pads_answers(triggers):
    """A pad Linux knows nothing about: buttons from 0x120 up, odd axes, the d-pad on a hat."""
    names = ("A", "B", "X", "Y", "LB", "RB", "VIEW", "MENU", "HOME", "LS", "RS")
    out = {n: ("key", 0x120 + i) for i, n in enumerate(names)}
    out |= {"LX+": ("axis", 0, 1), "LY+": ("axis", 1, 1), "RX+": ("axis", 2, 1), "RY+": ("axis", 5, -1),
            "LX-": ("axis", 0, -1), "LY-": ("axis", 1, -1), "RX-": ("axis", 2, -1), "RY-": ("axis", 5, 1),
            "DUP": ("hat", 0x11, -1), "DDOWN": ("hat", 0x11, 1), "DLEFT": ("hat", 0x10, -1),
            "DRIGHT": ("hat", 0x10, 1)}
    out |= triggers
    return out


def test_a_layout_taught_with_the_layout_check_drives_the_pad():
    from buff import mapping
    answers = a_cheap_pads_answers({"LT": ("axis", 3, -1), "RT": ("axis", 4, 1)})
    answers = {s.id: answers[s.id] for s in mapping.STEPS}  # (every step the check asks)
    saved = teach(answers, extras=[("key", 0x12B)])
    assert generic.taught_ok(saved)
    d = generic.decoder_for({0x120}, {c: (0, 255) for c in range(6)} | {0x10: (-1, 1), 0x11: (-1, 1)},
                            "hid-generic", saved)
    assert d.buttons[0x120] == "A" and d.buttons[0x12B] == "PADDLE_L1"
    st = snapshot(d, (3, 3, 255), (3, 4, 255), (3, 5, 0), (3, 0x11, -1), (1, 0x123, 1))
    assert st.lt == 0      # its left trigger's value falls as it's pulled: at rest, not pulled
    assert st.rt == 1023 and st.ry == 32767 and st.pressed == {"DUP", "Y"}
    st = snapshot(d, (3, 3, 0), (3, 0x11, 0))
    assert st.lt == 1023 and "DUP" not in st.pressed
    # damaged or half-taught: not enough to drive it, and Linux's own names are used
    assert not generic.taught_ok({"controls": {"LX+": 5}})
    d = generic.decoder_for(PAD_KEYS, XBOX_AXES, "xpad", {"controls": {"LX+": 5}})
    assert d.buttons[A] == "A"


def test_on_off_triggers_can_be_taught():
    from buff import mapping
    answers = a_cheap_pads_answers({"LT": ("key", 0x138), "RT": ("key", 0x139)})
    answers = {s.id: answers[s.id] for s in mapping.STEPS}
    saved = teach(answers)
    assert generic.taught_ok(saved)
    d = generic.decoder_for({0x120}, {c: (0, 255) for c in range(6)}, "hid-generic", saved)
    assert snapshot(d, (1, 0x138, 1)).lt == 1023
    # but an ordinary button isn't taken for a trigger
    se = mapping.Session()
    while mapping.STEPS[se.index].kind != "trigger":
        se.offer(answers[mapping.STEPS[se.index].id])
    assert se.offer(("key", 0x125))[0] == "wrong"


def test_lost_events_are_read_back_from_the_device():
    d = generic.decoder_for(PAD_KEYS, XBOX_AXES, "xpad")
    snapshot(d, (1, A, 1))
    st = d.reset({B}, {0: 32767})
    assert st.pressed == {"B"} and st.lx == 32767


def test_choices_are_kept(tmp_path):
    path = tmp_path / "controllers.json"
    assert generic.chosen(0x045E, 0x0B12, path) is None
    generic.choose(0x045E, 0x0B12, True, path)
    generic.choose(0x054C, 0x09CC, False, path)
    assert generic.chosen(0x045E, 0x0B12, path) is True
    assert generic.chosen(0x054C, 0x09CC, path) is False
    path.write_text("{damaged")
    assert generic.chosen(0x045E, 0x0B12, path) is None


def pretend_sys(tmp_path, monkeypatch):
    """/sys with an Xbox pad on USB (with a battery), a PS4 pad on Bluetooth, Buff's own
    virtual pad, a SCUF's gamepad and a keyboard."""
    root = tmp_path / "sys"
    inp = root / "class" / "input"
    inp.mkdir(parents=True)
    words = lambda bits: " ".join(f"{(sum(1 << (b - 64 * w) for b in bits if 64 * w <= b < 64 * (w + 1))):x}"
                                  for w in reversed(range(max(bits, default=0) // 64 + 1)))

    def dev(n, where, name, vendor, product, bus, keys, axes):
        d = root / "devices" / where
        (d / "capabilities").mkdir(parents=True)
        (d / "id").mkdir()
        (d / "name").write_text(name + "\n")
        (d / "id" / "vendor").write_text(f"{vendor:04x}\n")
        (d / "id" / "product").write_text(f"{product:04x}\n")
        (d / "id" / "bustype").write_text(f"{bus:04x}\n")
        (d / "capabilities" / "key").write_text(words(keys) + "\n")
        (d / "capabilities" / "abs").write_text(words(axes) + "\n")
        (inp / f"event{n}").mkdir()
        os.symlink(d, inp / f"event{n}" / "device")
        return d
    usb = root / "devices" / "pci0" / "usb1" / "1-2"
    usb.mkdir(parents=True)
    (usb / "idVendor").write_text("045e\n")
    xbox = dev(3, "pci0/usb1/1-2/1-2:1.0/input/input9", "Microsoft Xbox One S pad", 0x045E, 0x02EA, 3,
               PAD_KEYS, {0, 1, 2, 3, 4, 5})
    # Bluetooth pads come through BlueZ's uhid, under /devices/virtual (but they're real)
    ps4 = dev(4, "virtual/misc/uhid/0005:054C:09CC.0003/input/input10", "Wireless Controller", 0x054C,
              0x09CC, 5, PAD_KEYS, {0, 1, 2, 3, 4, 5})
    dev(5, "virtual/input/input11", "Microsoft X-Box 360 pad (Buff)", 0x045E, 0x028E, 3, PAD_KEYS, {0, 1})
    dev(6, "pci0/usb1/1-4/input/input12", "SCUF Envision Pro V2", 0x1B1C, 0x3A08, 3, PAD_KEYS, {0, 1})
    dev(7, "pci0/usb1/1-5/input/input13", "Keyboard", 0x1234, 0x0001, 3, {30, 31}, set())
    supply = root / "class" / "power_supply" / "xbox-battery"
    supply.mkdir(parents=True)
    (supply / "capacity").write_text("64\n")
    (supply / "status").write_text("Discharging\n")
    os.symlink(xbox.parent.parent, supply / "device")
    bt = root / "class" / "power_supply" / "ps-controller-battery-a4:ae:12:00:00:01"  # hid-playstation's
    bt.mkdir(parents=True)
    (bt / "capacity").write_text("35\n")
    (bt / "status").write_text("Charging\n")
    os.symlink(ps4.parent.parent, bt / "device")
    card = root / "class" / "sound" / "card3"
    card.mkdir(parents=True)
    (usb / "1-2:1.2").mkdir()
    os.symlink(usb / "1-2:1.2", card / "device")
    monkeypatch.setattr(generic, "INPUT_ROOT", str(inp))
    monkeypatch.setattr(generic, "SYS_CLASS", str(root / "class"))
    return root


def test_finding_gamepads(tmp_path, monkeypatch):
    pretend_sys(tmp_path, monkeypatch)
    path = tmp_path / "choices.json"
    monkeypatch.setattr(generic.chosen, "__defaults__", (path,))
    found = generic.find()
    assert [(m.node, m.name, m.connection, m.how) for m in found] == [
        ("/dev/input/event3", "Xbox controller", "wired", "ask"),
        ("/dev/input/event4", "PlayStation controller", "wireless", "ask")]
    generic.choose(0x045E, 0x02EA, True, path)
    generic.choose(0x054C, 0x09CC, False, path)
    found = generic.find()
    assert [(m.decoder, m.how) for m in found] == [("evdev", "generic"), (None, "left")]


def test_battery_and_headset_jack_are_found_by_where_the_pad_is(tmp_path, monkeypatch):
    pretend_sys(tmp_path, monkeypatch)
    supply = generic.battery_supply("/dev/input/event3")
    assert supply and generic.read_battery(supply) == (64, "discharging")
    assert generic.read_battery(generic.battery_supply("/dev/input/event4")) == (35, "charging")  # Bluetooth
    assert generic.has_sound("/dev/input/event3")
    assert not generic.has_sound("/dev/input/event4")  # Bluetooth: no USB device


def test_names():
    assert generic.nice_name("Sony Interactive Entertainment Wireless Controller", 0x054C) == "PlayStation controller"
    assert generic.nice_name("Microsoft X-Box One S pad", 0x045E) == "Xbox controller"
    assert generic.nice_name("Pro Controller", 0x057E) == "Switch Pro controller"
    assert generic.nice_name("  ", 0x1111) == "Gamepad"


class FakeDev:
    def __init__(self):
        self.effects, self.writes, self.next_id = {}, [], 0

    def upload_effect(self, effect):
        if effect.id < 0:
            effect.id, self.next_id = self.next_id, self.next_id + 1
        self.effects[effect.id] = effect
        return effect.id

    def write(self, etype, code, value):
        self.writes.append((etype, code, value))

    def erase_effect(self, i):
        self.effects.pop(i)


def test_rumble_goes_to_the_pad_and_stops():
    from buff.rumble import EvdevMotors
    clock = [0.0]
    dev = FakeDev()
    m = EvdevMotors(dev, clock=lambda: clock[0])
    m.set(255, 0)
    e = dev.effects[0].u.ff_rumble_effect
    assert (e.strong_magnitude, e.weak_magnitude) == (65535, 0)
    assert dev.writes[-1] == (0x15, 0, 1)
    m.set(255, 0)
    assert len(dev.writes) == 1  # unchanged, too soon to repeat
    clock[0] = 0.2
    m.set(255, 0)
    assert len(dev.writes) == 2 and len(dev.effects) == 1  # played again, same effect
    m.set(0, 0)
    assert dev.writes[-1] == (0x15, 0, 0)
    m.close()
    assert dev.effects == {}


# ---- the Guide / PS hold for the Quick Menu ------------------------------------------------

def hold_session(monkeypatch):
    from buff import driver
    from test_driver import _session_with
    monkeypatch.setattr(driver, "menu_button", lambda: tuning.HOME_HOLD)
    s = _session_with(tuning.Config())
    opened = []
    s.menu_try_open = lambda st, now: opened.append(now) or setattr(s, "menu_open", True)
    s.menu_close = lambda: setattr(s, "menu_open", False)
    return s, opened


def test_holding_guide_opens_the_menu_and_the_game_never_sees_it(monkeypatch):
    s, opened = hold_session(monkeypatch)
    st = report.State(pressed={"HOME"})
    s.take_menu_button(st, 10.0)
    assert "HOME" not in st.pressed and not opened
    s.state = st
    assert s.home_waiting(10.1)  # the loop keeps timing it with no new messages
    s.home_hold(st, 10.3)
    assert not opened
    s.home_hold(st, 10.6)
    assert opened == [10.6] and "HOME" not in st.pressed
    st2 = report.State()
    s.take_menu_button(st2, 10.8)  # let go after a hold: no tap for the game
    assert "HOME" not in st2.pressed


def test_a_quick_guide_tap_still_reaches_the_game(monkeypatch):
    s, opened = hold_session(monkeypatch)
    s.take_menu_button(report.State(pressed={"HOME"}), 5.0)
    st = report.State()
    s.take_menu_button(st, 5.1)  # let go quickly
    assert "HOME" in st.pressed and not opened  # a short press, for Steam's Guide button
    s.home_hold(st, 5.1 + tuning.TAP_S + 0.01)
    assert "HOME" not in st.pressed


@pytest.mark.parametrize("button", ["none", "G1"])
def test_other_menu_buttons_leave_guide_alone(monkeypatch, button):
    from buff import driver
    from test_driver import _session_with
    monkeypatch.setattr(driver, "menu_button", lambda: button)
    s = _session_with(tuning.Config())
    st = report.State(pressed={"HOME"})
    s.take_menu_button(st, 1.0)
    assert "HOME" in st.pressed


# ---- a whole session, on a pretend Xbox pad ------------------------------------------------

class PretendPad:
    """Just enough of evdev.InputDevice."""
    def __init__(self, node):
        from evdev import AbsInfo
        self.path, self.name = node, "Microsoft Xbox One S pad"
        self.info = types.SimpleNamespace(bustype=3, vendor=0x045E, product=0x02EA)
        self.r, self.w = os.pipe()
        os.set_blocking(self.r, False)
        self.fd = self.r
        self.queue, self.grabbed, self.closed = [], False, False
        self.abs = {c: AbsInfo(0, lo, hi, 0, 0, 0) for c, (lo, hi) in XBOX_AXES.items()}
        self.ff = FakeDev()

    def capabilities(self, absinfo=True):
        return {1: sorted(PAD_KEYS), 3: sorted(self.abs.items()), 0x15: [0x50]}

    def active_keys(self):
        return []

    def absinfo(self, code):
        return self.abs[code]

    def grab(self):
        self.grabbed = True

    def ungrab(self):
        self.grabbed = False

    def close(self):
        self.closed = True
        for fd in (self.r, self.w):
            try:
                os.close(fd)
            except OSError:
                pass

    def send(self, *events):
        for t, c, v in events:
            self.queue.append(types.SimpleNamespace(type=t, code=c, value=v))
        self.queue.append(types.SimpleNamespace(type=0, code=0, value=0))
        os.write(self.w, b"x")

    def read(self):
        if not self.queue:
            raise BlockingIOError
        out, self.queue = self.queue, []
        os.read(self.r, 64)
        return iter(out)

    def upload_effect(self, e):
        return self.ff.upload_effect(e)

    def write(self, *a):
        self.ff.write(*a)

    def erase_effect(self, i):
        self.ff.erase_effect(i)


import types  # noqa: E402


def test_a_whole_session_on_an_xbox_pad(monkeypatch, tmp_path):
    import evdev
    from buff import driver, extras
    from buff.pad import VirtualKeyboard, VirtualPad
    from test_driver import FakeUI
    made = []
    monkeypatch.setattr(evdev, "InputDevice", lambda node: made.append(PretendPad(node)) or made[-1])
    monkeypatch.setattr(generic, "driver_of", lambda node: "xpad")
    monkeypatch.setattr(generic, "battery_supply", lambda node: None)
    monkeypatch.setattr(generic, "has_sound", lambda node: False)
    monkeypatch.setattr(generic, "siblings", lambda node: {})  # (not this machine's /sys)
    monkeypatch.setattr(driver, "menu_button", lambda: "none")
    pad = VirtualPad(FakeUI())
    se = driver.GenericSession("/dev/input/event3", pad, tuning.Config(), VirtualKeyboard(FakeUI()),
                               extras.VirtualMouse(FakeUI()))
    dev = made[0]
    assert dev.grabbed and se.kind == "wired" and se.match.name == "Xbox controller"
    found = se.capabilities()
    assert "rumble" in found["features"] and "lights" not in found["features"]
    assert {"A", "X", "HOME"} <= set(found["buttons"]) and "G1" not in found["buttons"]
    dev.send((1, X_CODE, 1), (3, 0, 32767))
    se.read()
    from evdev import ecodes as E
    held = {c for (t, c, v) in pad.ui.events if t == E.EV_KEY and v} - \
           {c for (t, c, v) in pad.ui.events if t == E.EV_KEY and not v}
    assert E.BTN_X in held  # X on the Xbox pad is X on Buff's pad
    se.rumble((200, 100))
    assert dev.ff.writes and dev.ff.writes[-1][2] == 1
    se.close(wait=False)
    assert not dev.grabbed and dev.closed and dev.ff.effects == {}


# ---- settings of its own, the Test tab's feed, names -------------------------------------

def test_a_controller_can_keep_its_own_settings(tmp_path, monkeypatch):
    from buff import driver, profiles
    choices = tmp_path / "controllers.json"
    folder = tmp_path / "profiles"
    folder.mkdir()
    monkeypatch.setattr(generic.pins, "__defaults__", (choices,))
    monkeypatch.setattr(profiles.path_for, "__defaults__", (folder,))
    generic.choose(0x045E, 0x0B12, True, choices)
    generic.pin("045e:0b12", "app-kids", choices)
    assert generic.chosen(0x045E, 0x0B12, choices) is True  # pins and choices live together
    (folder / "app-kids.toml").write_text("[sticks]\ncurve = 2.5\n")
    se = types.SimpleNamespace(match=types.SimpleNamespace(vendor=0x045E, product=0x0B12), player_no=2,
                               cfg=None, apply_lights=lambda: None, apply_sleep=lambda: None)
    shared = tuning.Config()
    driver.own_settings(se, shared)
    assert se.cfg is not shared and se.cfg.curve == 2.5
    kept = se.cfg
    driver.own_settings(se, shared)
    assert se.cfg is kept  # not re-read when nothing changed
    generic.pin("045e:0b12", None, choices)
    driver.own_settings(se, shared)
    assert se.cfg is shared and se.pin_stamp is None
    generic.pin("045e:0b12", "../../etc/x", choices)  # not a profile id: ignored
    assert driver.pinned_path(se) is None


def test_the_app_gets_presses_only_while_it_listens(tmp_path):
    import socket
    from buff import livefeed
    feed = livefeed.Feed(tmp_path)
    assert not feed.wanted(0.0)
    test_tab, recorder = (socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) for _ in range(2))
    test_tab.bind(str(tmp_path / "buff-live-test.sock"))
    recorder.bind(str(tmp_path / "buff-live-macro.sock"))
    assert not feed.wanted(0.1)  # looked only twice a second
    assert feed.wanted(0.6)
    feed.send(1, report.State(lx=5, rt=1023, pressed={"A"}))
    for s in (test_tab, recorder):  # both listening: both get it
        st = livefeed.parse(s.recv(4096))
        assert st.pressed == {"A"} and st.lx == 5 and st.rt == 1023
    os.utime(tmp_path / "buff-live-test.sock", (1, 1))  # the Test tab stopped poking long ago
    os.utime(tmp_path / "buff-live-macro.sock", (1, 1))
    assert not feed.wanted(1.2)
    test_tab.close()
    recorder.close()
    os.unlink(tmp_path / "buff-live-test.sock")
    feed.targets = [str(tmp_path / "buff-live-test.sock")]
    feed.send(1, report.State())  # gone: no trouble
    assert livefeed.parse(b"{damaged") is None
    assert livefeed.parse(b'{"sticks": [99999, 0, 0, 0], "triggers": [0, 0], "pressed": []}').lx == 32767


def test_buttons_are_named_as_each_make_prints_them():
    pytest.importorskip("PySide6")
    from buff import caps, ui
    assert ui.main_name("A", "playstation") == "Cross (✕)"
    assert ui.main_name("A", "xbox") == "A" and ui.main_name("A", None) == "A"
    assert ui.main_name("HOME", "scuf") == "SCUF button"
    m = types.SimpleNamespace(vendor=0x054C)
    assert caps.family_of(m) == "playstation"
    assert caps.combined({"controllers": [{"can": {"buttons": ["A"], "features": [],
                                                   "family": "playstation"}}]})["family"] == "playstation"


def test_the_lowest_numbered_scuf_looks_after_the_sound(monkeypatch):
    from buff import driver
    monkeypatch.setattr(driver.Session, "OPEN", set())
    ps = object.__new__(driver.GenericSession)
    scuf2, scuf3 = object.__new__(driver.Session), object.__new__(driver.Session)
    ps.player_no, scuf2.player_no, scuf3.player_no = 1, 2, 3
    driver.Session.OPEN.update({ps, scuf2, scuf3})
    assert not ps.sound_lead()        # another make never touches the sound
    assert scuf2.sound_lead() and not scuf3.sound_lead()
    driver.Session.OPEN.discard(scuf2)
    assert scuf3.sound_lead()


def test_the_rule_keeping_games_off_a_pads_raw_channel(tmp_path):
    text = generic.pads_rule_text({"054c:09cc": True, "045e:0b12": False, 'x"; rm -rf /': True})
    assert 'ATTRS{idVendor}=="054c", ATTRS{idProduct}=="09cc", TAG-="uaccess"' in text
    assert 'KERNELS=="*054C:09CC*"' in text  # Bluetooth too
    assert "045e" not in text and "rm" not in text.split("removes")[1]
    rule = tmp_path / "72-buff-pads.rules"
    rule.write_text(text)
    assert generic.pads_rule_ids(str(rule)) == {"054c:09cc"}
    assert generic.pads_rule_text({"054c:09cc": False}) == ""
    cmd = generic.pads_rule_command("", "/run/x")
    assert cmd[:2] == ["sh", "-c"] and "rm -f /etc/udev/rules.d/72-buff-pads.rules" in cmd[2]
    assert generic.PADS_RULE.split("/")[-1] > "71-sony-controllers.rules"  # after the ones granting it
    assert generic.PADS_RULE.split("/")[-1] < "73-seat-late.rules"         # before it's applied


def test_a_pad_without_the_menu_button_opens_the_menu_with_guide(monkeypatch):
    from buff import driver
    from test_driver import _session_with
    monkeypatch.setattr(driver, "menu_button", lambda: "G1")
    scuf = _session_with(tuning.Config())
    assert scuf.menu_button() == "G1"
    xbox = _session_with(tuning.Config())
    xbox.decoder = generic.decoder_for(PAD_KEYS, XBOX_AXES, "xpad")
    assert xbox.menu_button() == tuning.HOME_HOLD  # no G1 on it: hold Guide instead
    no_home = _session_with(tuning.Config())
    no_home.decoder = generic.decoder_for(PAD_KEYS - {MODE}, XBOX_AXES, "xpad")
    assert no_home.menu_button() == "G1"  # nothing better to offer


def test_the_test_tab_hears_only_the_controller_it_shows(tmp_path):
    import socket
    from buff import livefeed
    feed = livefeed.Feed(tmp_path)
    got = []
    tab = livefeed.Listener("test", got.append, folder=tmp_path)
    tab.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)  # (started without Qt)
    tab.sock.bind(str(tab.path))
    tab.sock.setblocking(False)
    assert feed.wanted(1.0)
    tab.player = 2
    feed.send(1, report.State(pressed={"A"}))  # the SCUF (player 1)
    feed.send(2, report.State(pressed={"B"}))  # the Xbox pad
    feed.send(1, report.State(pressed={"X"}))
    tab.read()
    assert [st.pressed for st in got] == [{"B"}]
    assert livefeed.player_of(b'{"p": true}') is None and livefeed.player_of(b"[1]") is None
    tab.sock.close()


def test_a_controller_can_be_forgotten(tmp_path):
    path = tmp_path / "controllers.json"
    generic.choose(0x045E, 0x0B13, True, path)
    generic.choose(0x054C, 0x09CC, False, path)
    generic.pin("045e:0b13", "abc123", path)
    generic.pin("054c:09cc", "def456", path)
    generic.forget("045e:0b13", path)
    assert generic.choices(path) == {"054c:09cc": False}
    assert generic.chosen(0x045E, 0x0B13, path) is None  # asked again if it comes back
    assert generic.pins(path) == {"054c:09cc": "def456"}  # the others keep theirs
    generic.forget("ffff:ffff", path)  # never seen: nothing happens
    assert generic.choices(path) == {"054c:09cc": False}
