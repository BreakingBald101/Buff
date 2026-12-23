import types
import os

import pytest
import select as _select
import signal

from buff import ecodes as E

from buff import report, status, tuning
from buff import driver
from buff.pad import VirtualKeyboard, VirtualPad


def v2_decoder():
    from pathlib import Path
    from buff import hiddesc, layout
    desc = bytes.fromhex((Path(__file__).parent / "fixtures" /
                          "envision-pro-v2-receiver.hex").read_text())
    return layout.Decoder(hiddesc.gamepad_report(desc), layout.ENVISION_PRO_V2)

# Real messages recorded from the receiver.
REST = bytes.fromhex("06000000000000000000008000000000")
A = bytes.fromhex("06000000000000000000008001000000")
SAX_L = bytes.fromhex("06000000000000000000008001008000")  # also copies A
SAX_R = bytes.fromhex("06000000000000000000008002000001")  # also copies B
PADDLE = bytes.fromhex("06000000000000000000006000004000")  # also copies d-pad left


def msg(lx=0, ly=0, rx=0, ry=0, lt=0, rt=0, hat=8, buttons=0, vendor=0):
    v = (lx & 0xFFFF) | (ly & 0xFFFF) << 16 | (rx & 0xFFFF) << 32 | (ry & 0xFFFF) << 48
    v |= lt << 64 | rt << 74 | hat << 84 | buttons << 88 | vendor << 107
    return bytes([6]) + v.to_bytes(15, "little")


def test_recorded_messages_decode():
    assert report.parse(REST).pressed == set()
    assert report.parse(A).pressed == {"A"}
    assert report.parse(SAX_L).pressed == {"A", "SAX_L"}
    assert report.parse(SAX_R).pressed == {"B", "SAX_R"}
    assert report.parse(PADDLE).pressed == {"DLEFT", "PADDLE_R2"}  # bit 3: P4


def test_sticks_triggers_and_hat_decode():
    st = report.parse(msg(lx=-32768, ly=1234, rx=32767, ry=-5, lt=1023, rt=512, hat=3,
                          buttons=1 << 16))
    assert (st.lx, st.ly, st.rx, st.ry, st.lt, st.rt) == (-32768, 1234, 32767, -5, 1023, 512)
    assert st.pressed == {"DDOWN", "DRIGHT", "PROFILE"}


def test_not_a_gamepad_message():
    assert report.parse(bytes([0x58]) + bytes(15)) is None
    assert report.parse(b"\x06\x00") is None


def test_decopier_hides_the_copy_only_while_the_extra_is_held():
    d = report.Decopier()
    assert d.apply(report.parse(SAX_L)).pressed == {"SAX_L"}
    assert d.apply(report.parse(REST)).pressed == set()
    assert d.apply(report.parse(A)).pressed == {"A"}  # a real A afterwards still counts


def test_holding_a_then_pressing_the_side_button_keeps_a():
    d = report.Decopier()
    d.apply(report.parse(A))
    assert d.apply(report.parse(SAX_L)).pressed == {"A", "SAX_L"}


def test_default_settings_change_nothing():
    c = tuning.Config()
    assert tuning.stick(-32768, 32767, c) == (-32768, 32767)
    assert tuning.trigger(1023, c) == 1.0 and tuning.trigger(0, c) == 0.0
    assert tuning.outputs({"A", "G1", "PADDLE_L1"}, c) == {"A"}


def test_deadzone_curve_and_trigger_range():
    c = tuning.Config(deadzone=0.1, t_start=0.2, t_end=0.8)
    assert tuning.stick(3000, 0, c) == (0, 0)
    x, y = tuning.stick(32767, 0, c)
    assert x == 32767 and y == 0
    assert tuning.trigger(int(1023 * 0.1), c) == 0.0
    assert tuning.trigger(int(1023 * 0.9), c) == 1.0
    assert 0.45 < tuning.trigger(512, c) < 0.55


def test_button_settings(tmp_path):
    path = tmp_path / "config.toml"
    c = tuning.load(path)  # writes the default file
    assert path.exists() and c.problems == []
    path.write_text('[buttons]\nPADDLE_L1 = "A"\nSAX_R = "LT"\nG1 = "nonsense"\n'
                    '[sticks]\ndeadzone = 2\n')
    c = tuning.load(path)
    assert tuning.outputs({"PADDLE_L1", "SAX_R"}, c) == {"A", "LT"}
    assert len(c.problems) == 2 and c.deadzone == 0.0


class FakeUI:
    def __init__(self):
        self.events, self.syns = [], 0

    def write(self, t, c, v):
        self.events.append((t, c, v))

    def syn(self):
        self.syns += 1

    def close(self):
        pass


def test_pad_sends_only_changes():
    ui = FakeUI()
    pad = VirtualPad(ui)
    pad.show(0, 0, 0, 0, 0.0, 0.0, {"A", "DUP"})
    assert (E.EV_KEY, E.BTN_A, 1) in ui.events and (E.EV_ABS, E.ABS_HAT0Y, -1) in ui.events
    ui.events.clear()
    pad.show(0, 0, 0, 0, 0.0, 0.0, {"A", "DUP"})
    assert ui.events == [] and ui.syns == 1
    pad.show(0, 0, 0, 0, 0.0, 0.5, {"RT"})
    assert (E.EV_ABS, E.ABS_RZ, 255) in ui.events and (E.EV_KEY, E.BTN_A, 0) in ui.events


def test_settings_round_trip(tmp_path):
    path = tmp_path / "config.toml"
    c = tuning.Config(deadzone=0.08, curve=1.5, t_start=0.1, buttons={"PADDLE_L1": "A", "G2": "LB"})
    tuning.save(c, path)
    back = tuning.load(path)
    assert back.problems == []
    assert (back.deadzone, back.curve, back.t_start, back.t_end) == (0.08, 1.5, 0.1, 1.0)
    assert back.buttons["PADDLE_L1"] == "A" and back.buttons["G2"] == "LB"
    assert back.buttons["G1"] == "none"
    assert "# 0-0.5" in path.read_text()  # the explanations survive


def test_rumble_packet_shape():
    from buff.rumble import packet
    assert packet(300, -5) == bytes([0x09, 0, 0x6A, 0x09, 0, 0x03, 0, 0, 255, 0, 0x10, 0, 0xEB])


def test_mixer_combines_times_out_and_scales():
    from buff.rumble import Effect, Mixer
    t = [100.0]
    m = Mixer(clock=lambda: t[0])
    m.upload(0, Effect(strong=65535, weak=0, length_ms=500))
    m.upload(1, Effect(strong=10000, weak=32768, length_ms=0))
    assert m.level() == (0, 0)  # uploaded, not playing
    m.play(0, 1)
    m.play(1, 1)
    assert m.level() == (255, 128)
    t[0] += 0.6  # effect 0 has run its 500 ms
    assert m.level() == (39, 128)
    m.play(1, 0)  # the game stops it
    assert m.level() == (0, 0)
    m.gain = 0.5
    m.play(0, 1)
    assert m.level() == (128, 0)
    m.erase(0)
    assert m.level() == (0, 0)


def test_rumble_settings(tmp_path):
    path = tmp_path / "config.toml"
    tuning.save(tuning.Config(rumble=0.4, keep_eco_off=False), path)
    c = tuning.load(path)
    assert (c.rumble, c.keep_eco_off, c.problems) == (0.4, False, [])
    path.write_text("[rumble]\nstrength = 6\nkeep_eco_off = 1\n")
    c = tuning.load(path)
    assert (c.rumble, c.keep_eco_off, len(c.problems)) == (1.0, True, 2)


class FakeCommands:
    """Plays the controller: refuses writes in hardware mode, like the real one."""

    def __init__(self, eco=1):
        from buff import control
        self.c = control
        self.props = {0x03: 1, 0x0B: eco}
        self.log = []

    def request(self, body, timeout=1.0):
        cmd, prop = body[0], body[1]
        if cmd == 0x01:
            ok = prop == 0x03 or self.props[0x03] == 2
            if ok:
                self.props[prop] = body[3]
            self.log.append((prop, body[3], ok))
            return bytes([1, 0, cmd, 0 if ok else 0x09, 0])
        return bytes([1, 0, cmd, 0, self.props[prop]])


def test_turning_eco_off_goes_through_software_mode_and_back():
    from buff import control
    fake = FakeCommands(eco=1)
    cmds = control.Commands.__new__(control.Commands)
    cmds.request = fake.request
    assert cmds.eco_on()
    cmds.turn_eco_off()
    assert not cmds.eco_on()
    assert fake.props[0x03] == 1  # back in hardware mode
    assert fake.log == [(0x03, 2, True), (0x0B, 0, True), (0x03, 1, True)]


def test_turning_eco_off_leaves_software_mode_alone():
    """The app's "check eco mode" while the driver shows Buff's light: switching back to
    hardware mode would take the light and extra buttons from the driver unseen."""
    from buff import control
    fake = FakeCommands(eco=1)
    fake.props[0x03] = 2  # the driver has it in software mode
    cmds = control.Commands.__new__(control.Commands)
    cmds.request = fake.request
    cmds.turn_eco_off()
    assert not cmds.eco_on()
    assert fake.props[0x03] == 2
    assert fake.log == [(0x0B, 0, True)]


def test_motors_repeat_while_running_and_repeat_a_stop_a_few_times():
    """A stop lost over the wireless link left the controller vibrating for good."""
    from buff.rumble import STOP_REPEATS, Motors
    t, sent = [0.0], []
    m = Motors("", clock=lambda: t[0], write=lambda fd, b: sent.append((b[8], b[9])))
    m.set(200, 100)
    m.set(200, 100)  # too soon to repeat
    t[0] += 0.11
    m.set(200, 100)  # repeat
    m.set(0, 0)
    m.set(0, 0)  # too soon to repeat the stop
    for _ in range(10):
        t[0] += 0.11
        m.set(0, 0)  # repeated, then quiet
    assert sent == [(200, 100), (200, 100)] + [(0, 0)] * STOP_REPEATS
    m.set(50, 0)  # running again, then a new stop: repeated again
    for _ in range(10):
        t[0] += 0.11
        m.set(0, 0)
    assert sent[-(STOP_REPEATS + 1):] == [(50, 0)] + [(0, 0)] * STOP_REPEATS


def test_boost_caps_at_full():
    from buff.rumble import Effect, Mixer
    m = Mixer()
    m.gain = 2.0
    m.upload(0, Effect(strong=65535 // 4, weak=60000, length_ms=0))
    m.play(0, 1)
    assert m.level() == (127, 255)


def test_mixer_effects_survive_a_dump_and_restore():
    from buff.rumble import Effect, Mixer
    a = Mixer()
    a.upload(3, Effect(1000, 2000, 300))
    b = Mixer()
    b.restore(__import__("json").loads(__import__("json").dumps(a.dump())))
    assert b.effects == {3: Effect(1000, 2000, 300)}


def test_short_rumbles_are_stretched():
    from buff.rumble import Effect, Mixer
    t = [0.0]
    m = Mixer(clock=lambda: t[0])
    m.min_ms = 150
    m.upload(0, Effect(strong=30000, weak=0, length_ms=40))
    m.play(0, 1)
    t[0] = 0.1  # past the game's 40 ms, inside the stretched 150 ms
    assert m.level()[0] > 0
    t[0] = 0.16
    assert m.level() == (0, 0)


def test_keyboard_targets():
    c = tuning.Config(buttons={"PADDLE_L1": "key:R", "G1": "key:leftshift"})
    outs = tuning.outputs({"PADDLE_L1", "G1", "A"}, c)
    assert outs == {"A", "key:R", "key:leftshift"}
    assert {tuning.key_code(o) for o in outs} == {None, E.KEY_R, E.KEY_LEFTSHIFT}
    assert not tuning.is_target("key:NOT_A_KEY")


def test_keyboard_presses_and_releases():
    from buff.pad import VirtualKeyboard
    ui = FakeUI()
    kb = VirtualKeyboard(ui)
    kb.show({E.KEY_R})
    kb.show({E.KEY_R, E.KEY_F})
    kb.show(set())
    assert ui.events[:2] == [(E.EV_KEY, E.KEY_R, 1), (E.EV_KEY, E.KEY_F, 1)]
    assert sorted(ui.events[2:]) == [(E.EV_KEY, E.KEY_R, 0), (E.EV_KEY, E.KEY_F, 0)]
    assert ui.syns == 3


def test_driver_explains_a_missing_uinput_permission(monkeypatch, caplog):
    from buff import driver

    def refuse(_mixer):
        raise PermissionError(13, "Permission denied", "/dev/uinput")
    monkeypatch.setattr(driver, "make_devices", refuse)
    assert driver.main() == 1
    assert "run install.sh" in caplog.text


def test_battery_warnings_once_each_and_reset_by_charging():
    from buff.status import battery_warning
    msg, w = battery_warning(40, False, None)
    assert msg is None and w is None
    msg, w = battery_warning(15, False, w)
    assert "15%" in msg and w == 15
    msg, w = battery_warning(12, False, w)
    assert msg is None  # already warned at 15
    msg, w = battery_warning(5, False, w)
    assert "Plug it in" in msg and w == 5
    msg, w = battery_warning(5, True, w)
    assert msg is None and w is None  # charging resets


def test_status_note_and_choice(tmp_path):
    from buff import status
    status.write({"battery": 80}, tmp_path / "s.json")
    assert status.read(tmp_path / "s.json") == {"battery": 80}
    assert status.read(tmp_path / "missing.json") == {}
    c = tmp_path / "choice"
    assert status.choice(c) == status.AUTO
    status.choose("1091500", c)
    assert status.choice(c) == "1091500"
    status.choose(status.AUTO, c)
    assert not c.exists()


def test_a_hand_picked_profile_wins(tmp_path, monkeypatch):
    from buff import driver, profiles, status
    monkeypatch.setattr(profiles, "PROFILES_DIR", tmp_path)
    monkeypatch.setattr(status, "CHOICE_PATH", tmp_path / "choice")
    profiles.save(tuning.Config(), "39150", "Far Cry 4", tmp_path)
    monkeypatch.setattr(profiles, "path_for", lambda a, folder=tmp_path: folder / f"{a}.toml")
    monkeypatch.setattr(profiles, "active", lambda a, folder=tmp_path, default=tuning.CONFIG_PATH:
                        (folder / f"{a}.toml") if a and (folder / f"{a}.toml").exists() else default)
    monkeypatch.setattr(status, "choice", lambda path=None: "39150")
    assert driver.chosen_path("1091500") == tmp_path / "39150.toml"
    monkeypatch.setattr(status, "choice", lambda path=None: status.DEFAULT)
    assert driver.chosen_path("39150") == tuning.CONFIG_PATH
    monkeypatch.setattr(status, "choice", lambda path=None: status.AUTO)
    assert driver.chosen_path("39150") == tmp_path / "39150.toml"


class FakeCommands2:
    def __init__(self):
        self.log = []
        self.mode_now = 1

    def software_mode(self):
        self.log.append("software"); self.mode_now = 2

    def hardware_mode(self):
        self.log.append("hardware"); self.mode_now = 1

    def open_lights(self):
        self.log.append("open")

    def write_lights(self, colours):
        self.log.append(("write", colours[0]))

    def close(self):
        pass


def _session_with(cfg):
    from buff import driver
    s = driver.Session.__new__(driver.Session)
    s.commands, s.cfg = FakeCommands2(), cfg
    s.decoder = v2_decoder()
    s.soft, s.shown_light, s.resting = False, None, False
    s.last_input = 0.0
    from buff import extras
    s.state, s.shift_down, s.macros_down = None, set(), set()
    s.player, s.mouse, s.desktop = extras.MacroPlayer(), None, None
    s.active, s.buzz_until, s.wake = "default", 0.0, False
    s.player_no, s.many = 1, False
    return s


def test_lights_colour_then_back_to_the_controller():
    s = _session_with(tuning.Config(light_mode="colour", light_colour="#ff0000"))
    s.apply_lights()
    s.apply_lights()  # nothing new to send
    assert s.commands.log == ["software", "open", ("write", (255, 0, 0))]
    s.cfg = tuning.Config(light_mode="controller")
    s.apply_lights()
    assert s.commands.log[-1] == "hardware" and not s.soft


def test_lights_hand_back_when_idle_and_return_on_input():
    from buff import driver
    s = _session_with(tuning.Config(light_mode="off"))
    s.apply_lights()
    assert s.commands.log[-1] == ("write", (0, 0, 0))
    s.idle_check(driver.IDLE_HANDBACK + 1)
    assert s.resting and s.commands.log[-1] == "hardware"
    s.decopier, s.g5_down, s.pad, s.kbd = report.Decopier(), False, VirtualPad(FakeUI()), None
    s.handle(bytes.fromhex("06000000000000000000006000000000"))
    assert not s.resting and s.commands.log[-3:] == ["software", "open", ("write", (0, 0, 0))]


def _driving(cfg):
    s = _session_with(cfg)
    s.decopier, s.g5_down, s.kbd = report.Decopier(), False, None
    s.pad = VirtualPad(FakeUI())
    return s


def test_turbo_flickers_while_held():
    from buff import extras
    s = _driving(tuning.Config(turbo=["A"], turbo_rate=10))
    s.state = report.State(0, 0, 0, 0, 0, 0, {"A"})
    on = [t for t in (0.0, 0.05, 0.10, 0.15) if extras.turbo_on(t, 10)]
    assert on == [0.0, 0.10]  # down for 50 ms, up for 50 ms
    assert s.busy()
    s.render(0.0)
    assert s.pad.sent[(E.EV_KEY, E.BTN_A)] == 1
    s.render(0.05)
    assert s.pad.sent[(E.EV_KEY, E.BTN_A)] == 0
    s.render(0.10)
    assert s.pad.sent[(E.EV_KEY, E.BTN_A)] == 1


def test_macro_plays_its_steps_once():
    s = _driving(tuning.Config(buttons={"PADDLE_L1": "macro:1"}, macros={"1": "A 50, B 50"}))
    s.state = report.State(0, 0, 0, 0, 0, 0, {"PADDLE_L1"})
    s.render(0.0)
    assert s.pad.sent[(E.EV_KEY, E.BTN_A)] == 1
    s.render(0.06)
    assert s.pad.sent[(E.EV_KEY, E.BTN_A)] == 0 and s.pad.sent[(E.EV_KEY, E.BTN_B)] == 1
    s.render(0.2)
    assert s.pad.sent[(E.EV_KEY, E.BTN_B)] == 0 and not s.player.busy
    s.render(0.3)  # still held: it doesn't repeat
    assert s.pad.sent[(E.EV_KEY, E.BTN_A)] == 0


def test_player_shortcuts_cycle_profiles(tmp_path, monkeypatch):
    from buff import status, profiles
    monkeypatch.setattr(status, "CHOICE_PATH", tmp_path / "choice")
    monkeypatch.setattr(status, "notify", lambda *a, **k: None)
    monkeypatch.setattr(status, "choice", lambda path=None: (tmp_path / "choice").read_text()
                        if (tmp_path / "choice").exists() else status.AUTO)
    monkeypatch.setattr(status, "choose", lambda v, path=None: (tmp_path / "choice").write_text(v))
    monkeypatch.setattr(profiles, "profiles", lambda folder=None: {"39150": "Far Cry 4"})
    s = _driving(tuning.Config())
    s.shift("G3")
    assert (tmp_path / "choice").read_text() == "39150" and s.wake
    s.shift("G3")
    assert (tmp_path / "choice").read_text() == status.DEFAULT
    s.shift("G2")
    assert (tmp_path / "choice").read_text() == "39150"


def test_shift_keys_never_reach_the_game():
    s = _driving(tuning.Config(buttons={"G1": "A"}))
    s.shift = lambda g: None
    held = bytearray(16); held[0] = 6
    st = report.State(0, 0, 0, 0, 0, 0, {"PROFILE", "G1"})
    s.decopier.apply = lambda x: x
    s.decoder = type("D", (), {"parse": staticmethod(lambda d: st), "buttons": [], "hat_buttons": [],
                               "extras": [(0, "PROFILE"), (1, "G1")], "hat": None})()
    s.handle(bytes(held))
    assert s.pad.sent.get((E.EV_KEY, E.BTN_A), 0) == 0


def test_desktop_mode_moves_and_clicks():
    from buff import extras

    class FakeMouseUI(FakeUI):
        pass
    mouse = extras.VirtualMouse(FakeMouseUI())
    d = extras.Desktop(mouse)
    d.show(0, 0, 0, 0.0, set(), 1.0, 0.0)
    keys = d.show(32767, 0, 0, 0.0, {"A", "DUP"}, 1.0, 0.05)
    rel = [e for e in mouse.ui.events if e[0] == E.EV_REL]
    assert rel and rel[0][1] == E.REL_X and rel[0][2] > 0
    assert (E.EV_KEY, E.BTN_LEFT, 1) in mouse.ui.events and keys == {E.KEY_UP}


def test_shared_keyboard_holds_every_players_keys():
    kbd = VirtualKeyboard(FakeUI())
    keys = driver.SharedKeys(kbd)
    one, two = keys.view(1), keys.view(2)
    one.show({E.KEY_F5})
    two.show({E.KEY_R})
    one.show(set())  # player 1 letting go mustn't release player 2's key
    assert kbd.down == {E.KEY_R}


def run_players(monkeypatch, schedule, look_at, stop_at, bugs=(), waits=None, step=1.1,
                start=("/dev/hidrawA",), keys=None, held=False):
    """Run the real main loop on fake controllers. schedule: {step: ("add"|"remove", node)}.
    bugs: parts that raise a surprise error every time ("battery", "render", "game")."""
    import types
    pipes = []

    def pipe_fd():
        r, w = os.pipe()
        pipes.append((r, w))
        return r, w

    def retire(device):
        if not device.closed:
            pipes.remove((device.fd, device.w))
            os.close(device.fd)
            os.close(device.w)
            device.closed = True

    class Pad:
        made = []

        def __init__(self, *a, **k):
            self.fd, self.w = pipe_fd()
            self.closed = False
            Pad.made.append(self)

        def neutral(self): pass
        def service_ff(self, mixer): os.read(self.fd, 1)
        def close(self, wait=True): retire(self)

    nodes = list(start)
    if keys:  # each controller's own key, as its serial gives
        monkeypatch.setattr(driver.pins, "controller_key", lambda node, model: keys.get(node))
    gone = set()
    made = {}

    class FakeSession:
        def __init__(self, node, pad, cfg, kbd=None, mouse=None, others=False):
            self.node, self.pad, self.kind, self.hidden = node, pad, "wireless", True
            self.fd, self.w = pipe_fd()
            self.battery, self.charge, self.desktop, self.soft = 80, 2, None, False
            self.last_input = 0.0
            self.shown_light, self.wake, self.many, self.player_no = None, False, False, 1
            self.closed = False
            self.match = types.SimpleNamespace(name="SCUF Envision Pro V2", how="known",
                                               vendor=0x1B1C, product=0x3A08)
            self.firmware = "0.28.133"
            self.sound = []
            made[node] = self

        def check_eco(self): pass
        def capabilities(self): return {"buttons": ["A"], "features": []}
        def apply_sleep(self): pass
        def apply_audio(self): self.sound.append("take")
        def restore_audio(self): self.sound.append("let go")
        def sound_lead(self): return self.player_no == 1
        def find_tick(self, now): pass
        def find(self, now): pass
        def apply_lights(self): pass
        def poll_battery(self, now):
            if "battery" in bugs:
                raise KeyError(-1)
        def check_signal(self, now): pass
        def idle_check(self, now): pass
        def busy(self): return "render" in bugs
        def render(self, now):
            if "render" in bugs:
                raise ValueError("surprise")
        def rumble(self, level): pass
        def close(self, wait=True):
            retire(self)
            if "close" in bugs:
                raise RuntimeError("surprise while letting go")

        def read(self):
            os.read(self.fd, 1)
            if self.node in gone:
                raise OSError("gone")

    clock = [0.0]
    steps = []
    real_select = _select.select
    during = []

    def fake_select(r, w, x, timeout):
        clock[0] += step
        steps.append(1)
        if waits is not None:
            waits.append(timeout)
        n = len(steps)
        for what, node in schedule.get(n, []):
            if what == "add":
                nodes.append(node)
            else:
                nodes.remove(node); gone.add(node)
                os.write(made[node].w, b"x")
        if n == look_at:
            during.append([pad.closed for pad in Pad.made])
        if n == stop_at:
            os.kill(os.getpid(), signal.SIGINT)
        return [fd for fd in r if real_select([fd], [], [], 0)[0]], [], []

    notes = []
    first = Pad()
    monkeypatch.setattr(driver, "make_devices", lambda m: (first, VirtualKeyboard(FakeUI()),
                                                           types.SimpleNamespace(release=lambda: None,
                                                                                 close=lambda: None), held))
    monkeypatch.setattr(driver, "VirtualPad", Pad)
    monkeypatch.setattr(driver, "Session", FakeSession)
    monkeypatch.setattr(driver.device, "controllers", lambda: [
        types.SimpleNamespace(node=n, decoder=True, vendor=0x1B1C, product=0x3A08) for n in nodes])
    monkeypatch.setattr(driver, "time", types.SimpleNamespace(monotonic=lambda: clock[0],
                                                               sleep=lambda s: None))
    monkeypatch.setattr(driver, "load_config", lambda path=None: tuning.Config())
    def game(proc=None):
        if "game" in bugs:
            raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
    monkeypatch.setattr(driver.profiles, "running_appid", game)
    from buff import programs
    monkeypatch.setattr(programs, "only_one", lambda name, folder=None: True)
    monkeypatch.setattr(driver.status, "write", lambda note: notes.append(note))
    monkeypatch.setattr(driver.status, "clear", lambda: None)
    monkeypatch.setattr(driver.status, "choice", lambda path=None: driver.status.AUTO)
    monkeypatch.setattr(driver.sdnotify, "notify", lambda msg, *fds: False)
    monkeypatch.setattr(driver, "follow_sound", lambda cfg=None: None)  # (no real sound)
    monkeypatch.setattr(driver.audio.SoundWatch, "start", lambda self: False)
    monkeypatch.setattr(driver, "select", types.SimpleNamespace(select=fake_select))
    try:
        assert driver.main() == 0
    finally:
        for r, w in pipes:
            os.close(r); os.close(w)
    players = lambda note: {(c["player"]) for c in note["controllers"]}
    return [players(n) for n in notes], made, during, first, Pad.made


def test_players_come_and_go(monkeypatch):
    """Two controllers, a disconnect, a newcomer."""
    seen, made, during, first, pads = run_players(monkeypatch, {
        3: [("add", "/dev/hidrawB")],
        9: [("remove", "/dev/hidrawA")],   # B joined as player 2 after its short wait
        12: [("add", "/dev/hidrawC")],
        15: [("remove", "/dev/hidrawB")]}, look_at=24, stop_at=25)
    assert {1} in seen and {1, 2} in seen   # A is player 1, B player 2
    assert {2} in seen                      # A gone: B stays player 2
    assert seen[-1] == {1}                  # C took the free player 1 slot, then B left
    assert made["/dev/hidrawC"].pad is first
    assert during == [[False, True]]  # player 2's pad unplugged after B left; player 1's stays


def test_toggle_buttons_latch():
    s = _session_with(tuning.Config(toggle=["LS", "RT"]))
    s.latched, s.toggle_down = set(), set()
    outs, lt, rt = s.latch({"LS", "A"}, 0.0, 0.0)  # press LS
    assert "LS" in outs and "A" in outs
    outs, lt, rt = s.latch({"A"}, 0.0, 0.0)  # let go: still held
    assert "LS" in outs
    outs, lt, rt = s.latch(set(), 0.0, 0.8)  # pull RT: latches full
    assert rt == 1.0
    outs, lt, rt = s.latch(set(), 0.0, 0.0)
    assert rt == 1.0 and "LS" in outs
    outs, lt, rt = s.latch({"LS"}, 0.0, 0.0)  # press LS again: let go
    outs, lt, rt = s.latch(set(), 0.0, 0.0)
    assert "LS" not in outs and rt == 1.0


def test_right_stick_can_have_its_own_settings():
    c = tuning.Config(deadzone=0.0, right_same=False, r_deadzone=0.2)
    assert tuning.stick(3000, 0, c) == (3000, 0)
    assert tuning.stick(3000, 0, c, right=True) == (0, 0)
    c.right_same = True
    assert tuning.stick(3000, 0, c, right=True) == (3000, 0)


def test_desktop_mode_is_remembered(tmp_path, monkeypatch):
    monkeypatch.setattr(driver, "DESKTOP_PATH", str(tmp_path / "desk"))
    driver.set_desktop(2, True)
    driver.set_desktop(1, True)
    driver.set_desktop(2, False)
    assert driver.desktop_players() == {1}


def test_keyboard_mode_walks_looks_and_clicks():
    from buff import extras
    mouse = extras.VirtualMouse(FakeUI())
    extras.keyboard_mode(mouse, 0, 0, 0, 0, 0.0, 0.0, 1.0, 0.0)
    keys = extras.keyboard_mode(mouse, -30000, -30000, 32767, 0, 0.0, 1.0, 1.0, 0.05)
    assert keys == {E.KEY_W, E.KEY_A}
    rel = [e for e in mouse.ui.events if e[0] == E.EV_REL]
    assert rel and rel[0][1] == E.REL_X and rel[0][2] > 0
    assert (E.EV_KEY, E.BTN_LEFT, 1) in mouse.ui.events
    keys = extras.keyboard_mode(mouse, 20000, 0, 0, 0, 1.0, 0.0, 1.0, 0.1)
    assert keys == {E.KEY_D}
    assert (E.EV_KEY, E.BTN_LEFT, 0) in mouse.ui.events and (E.EV_KEY, E.BTN_RIGHT, 1) in mouse.ui.events


def test_each_motor_has_its_own_strength():
    from buff.rumble import Effect, Mixer
    m = Mixer(clock=lambda: 0.0)
    m.effects[1] = Effect(65535, 65535, 0)
    m.playing[1] = None
    m.heavy_gain, m.light_gain = 0.5, 0.0
    assert m.level() == (128, 0)


class FakeSleepCommands:
    def __init__(self, minutes):
        self.minutes, self.writes = minutes, []

    def sleep_minutes(self):
        return self.minutes

    def set_sleep(self, minutes, soft=False):
        self.writes.append((minutes, soft))
        self.minutes = minutes


def sleep_session(setting, minutes, kind="wireless"):
    se = driver.Session.__new__(driver.Session)
    se.commands, se.kind, se.soft = FakeSleepCommands(minutes), kind, False
    se.cfg = tuning.Config(sleep=setting)
    se.apply_sleep()
    return se


def test_sleep_timer_left_alone_by_default():
    se = sleep_session(-1, 10)
    assert se.commands.writes == [] and se.sleep_now == 10


def test_sleep_timer_set_only_when_it_differs():
    assert sleep_session(30, 10).commands.writes == [(30, False)]
    assert sleep_session(10, 10).commands.writes == []
    assert sleep_session(0, 10).commands.writes == [(None, False)]  # never sleep
    assert sleep_session(5, 10, kind="wired").commands.writes == []


def test_sleep_setting_round_trips(tmp_path):
    path = tmp_path / "c.toml"
    tuning.save(tuning.Config(sleep=30), path)
    assert tuning.load(path).sleep == 30
    assert tuning.load(tmp_path / "missing.toml").sleep == -1


def test_switching_wired_and_wireless_stays_player_one(monkeypatch):
    """The cable connection appears a moment before the wireless one is reported gone:
    it must become player 1 again on the same pad, not player 2 with a second pad."""
    seen, made, during, first, pads = run_players(monkeypatch, {
        3: [("add", "/dev/hidrawWired")],
        4: [("remove", "/dev/hidrawA")],
        8: [("add", "/dev/hidrawA2")],     # and back to wireless
        9: [("remove", "/dev/hidrawWired")]}, look_at=14, stop_at=15)
    assert all(s <= {1} for s in seen)
    assert made["/dev/hidrawWired"].pad is first and made["/dev/hidrawA2"].pad is first
    assert pads == [first]  # no second pad was ever made


def test_audio_buttons_act_once_per_press_and_never_reach_the_game(monkeypatch):
    done = []
    s = _session_with(tuning.Config(buttons={"PADDLE_L1": "audio:mic", "PADDLE_R1": "A"}))
    monkeypatch.setattr(s, "audio_action", lambda a: done.append(a), raising=False)
    shown = []
    s.pad = types.SimpleNamespace(show=lambda *a: shown.append(set(a[-1])), neutral=lambda: None)
    s.kbd = None
    for pressed in ({"PADDLE_L1"}, {"PADDLE_L1"}, set(), {"PADDLE_L1", "PADDLE_R1"}):
        s.state = report.State(pressed=set(pressed))
        s.render(0.0)
    assert done == ["audio:mic", "audio:mic"]  # two separate presses
    assert all("audio:mic" not in o for o in shown) and "A" in shown[-1]


def test_player_and_dpad_are_volume_and_mic(monkeypatch):
    done = []
    s = _session_with(tuning.Config())
    monkeypatch.setattr(s, "audio_action", lambda a: done.append(a), raising=False)
    for pressed in ({"PROFILE", "DUP"}, {"PROFILE", "DUP"}, {"PROFILE"}, {"PROFILE", "DLEFT"}, {"DUP"}):
        st = report.State(pressed=set(pressed))
        s.player_shortcuts(st)
        if "PROFILE" in pressed:
            assert not st.pressed & {"DUP", "DLEFT"}  # the game doesn't see them
    assert done == ["audio:up", "audio:mic"]
    assert st.pressed == {"DUP"}  # without Player the d-pad is the d-pad


def test_audio_settings_round_trip(tmp_path):
    path = tmp_path / "c.toml"
    tuning.save(tuning.Config(switch_audio=True, sidetone=40, sidetone_via="buff"), path)
    c = tuning.load(path)
    assert (c.switch_audio, c.sidetone, c.sidetone_via, c.problems) == (True, 40, "buff", [])
    assert tuning.load(tmp_path / "none.toml").sidetone == -1
    assert tuning.is_target("audio:mic") and not tuning.is_target("audio:nope")


def test_saving_adds_settings_an_older_file_lacks(tmp_path):
    path = tmp_path / "c.toml"
    tuning.save(tuning.Config(), path)
    old = "\n".join(l for l in path.read_text().splitlines() if not l.startswith("sidetone_via"))
    path.write_text(old)
    tuning.save(tuning.Config(sidetone=50, sidetone_via="buff"), path)
    c = tuning.load(path)
    assert (c.sidetone, c.sidetone_via, c.problems) == (50, "buff", [])
    assert path.read_text().count("sidetone_via") == 1


def test_finding_pulses_the_motors_and_flashes_then_stops():
    s = _session_with(tuning.Config())
    sent = []
    s.motors = types.SimpleNamespace(set=lambda a, b: sent.append((a, b)))
    s.find(100.0)
    import buff.driver as d
    real = d.time.monotonic
    try:
        for t in (100.0, 100.3, 100.5, 100.9):
            d.time.monotonic = lambda t=t: t
            s.rumble((0, 0))
            s.find_tick(t)
        assert {0, 255} == {a for a, _ in sent}  # on and off
        d.time.monotonic = lambda: 111.0
        s.find_tick(111.0)
        assert s.finding_until == 0.0
        sent.clear()
        s.rumble((0, 0))
        assert sent == [(0, 0)]
    finally:
        d.time.monotonic = real


def test_programs_patterns_match_only_buff():
    import re
    from buff import programs
    assert re.search(programs.TRAY, "/usr/bin/python3 -m buff.tray")
    assert re.search(programs.OVERLAY, "/usr/bin/python3.14 -m buff.overlay")
    assert not re.search(programs.TRAY, "/usr/bin/python3 -m buff.ui")
    assert not re.search(programs.OVERLAY, "/usr/bin/python3 -m buff.tray")


def test_only_one_copy_of_each_program(tmp_path):
    from buff import programs
    assert programs.only_one("thing", tmp_path)
    assert not programs.only_one("thing", tmp_path)  # a second copy is turned away
    assert programs.only_one("other", tmp_path)


def test_push_to_talk_mutes_until_held(monkeypatch):
    calls = []
    monkeypatch.setattr(driver.audio, "mic_jobs", lambda f, **kw: f())
    monkeypatch.setattr(driver.audio, "muted", lambda *args: False)
    monkeypatch.setattr(driver.audio, "source", lambda: "mic")
    monkeypatch.setattr(driver.audio, "set_muted", lambda k, n, on: calls.append(on))
    monkeypatch.setattr(driver.quickmenu, "send", lambda m: True)
    driver._PTT["on"] = False
    cfg = tuning.Config(buttons={"PADDLE_L1": "audio:ptt"})
    assert tuning.uses_ptt(cfg)
    driver.apply_ptt(cfg)
    assert calls == [True]  # waits muted
    driver.push_to_talk(True)
    driver.push_to_talk(False)
    assert calls == [True, False, True]
    driver.apply_ptt(tuning.Config())
    assert calls[-1] is False and not driver._PTT["on"]  # no button: the mic is let go


def test_recorded_macro_text():
    steps = [(frozenset(), 900), (frozenset({"A"}), 80), (frozenset(), 120),
             (frozenset({"B", "X"}), 60), (frozenset(), 2000)]
    text = driver.recorded_text(steps)
    assert text == "A 80, wait 120, B+X 60"
    assert tuning.parse_macro(text) is not None
    assert driver.recorded_text([(frozenset({"Y"}), 9000)]) == "Y 5000"
    assert driver.recorded_text([(frozenset(), 100)]) == ""


def test_player_view_records_into_the_first_empty_macro(monkeypatch, tmp_path):
    path = tmp_path / "config.toml"
    monkeypatch.setattr(driver, "ACTIVE", {"path": path})
    monkeypatch.setattr(driver, "popup", lambda text: True)
    saved = {}
    monkeypatch.setattr(driver.quickmenu, "save_settings", lambda c, p: saved.update(c.macros))
    s = _session_with(tuning.Config(macros={"1": "A 50"}))
    s.recording = None
    monkeypatch.setattr(driver.tuning, "load", lambda p: tuning.Config(macros={"1": "A 50"}))
    s.record_toggle(0.0)
    assert s.recording["slot"] == "2"
    for held, t in (({"A"}, 1.0), (set(), 1.1), ({"B"}, 1.3), (set(), 1.36)):
        s.record_step(report.State(pressed=set(held)), t)
    s.record_toggle(2.0)
    assert saved["2"] == "A 100, wait 200, B 60"


def test_reactive_and_battery_lights():
    c = tuning.Config(light_mode="rumble", light_colour="#ff0000", light_brightness=1.0)
    calm, hit = tuning.light_rgb(c, react=0.0), tuning.light_rgb(c, react=1.0)
    assert calm[0] < 60 and hit[0] == 255 and hit[1] > 0  # a glow, then a flare towards white
    b = tuning.Config(light_mode="battery", light_brightness=1.0)
    full, half, low = (tuning.light_rgb(b, battery=v) for v in (100, 50, 8))
    assert full[1] > full[0] and half[0] == 255 and half[1] == 220 and low == (255, 0, 40)


def test_indicator_frames():
    assert tuning.light_frame(None, set(), 0.0) is None  # the controller's own
    base = (10, 10, 10)
    assert tuning.light_frame(base, {"muted"}, 3.1) == [(255, 0, 0)] * 9  # the flash
    assert tuning.light_frame(base, {"muted"}, 4.5) == [base] * 9  # between flashes
    assert tuning.light_frame(base, {"talking", "muted"}, 4.5) == [(0, 255, 60)] * 9
    assert tuning.light_frame(base, {"recording", "talking"}, 1.2) == [(255, 0, 0)] * 9
    assert tuning.light_frame(base, {"recording"}, 1.7) == [(0, 0, 0)] * 9


def test_history_labels():
    st = report.State(lx=30000, ly=30000, lt=900, pressed={"A", "DUP", "PROFILE", "PADDLE_L1"})
    assert driver.ordered(driver.input_labels(st)) == ["L↘", "↑", "A", "LT", "P1"]
    assert driver.input_labels(report.State(lx=5000)) == frozenset()
    assert driver.input_labels(report.State(ly=-30000)) == {"L↑"}


def test_history_button_saved(tmp_path):
    path = tmp_path / "c.toml"
    c = tuning.Config(history_button="G5")
    tuning.save(c, path)
    assert tuning.load(path).history_button == "G5"


def test_light_hex_takes_the_whole_frame():
    assert driver.light_hex(((255, 0, 16),) * 9) == "#ff0010"
    assert driver.light_hex(None) is None and driver.light_hex(()) is None


def test_rainbow_and_staying_in_software_mode():
    c = tuning.Config()
    assert tuning.light_rgb(c) is None  # the controller's own lighting
    assert not tuning.stops_own_jobs(c)
    c.buttons["G3"] = "A"  # G3 has another job: keep software mode, copy the rainbow
    assert tuning.stops_own_jobs(c)
    a, b = tuning.light_rgb(c, now=0.0), tuning.light_rgb(c, now=4.0)
    assert a == (255, 0, 0) and a != b and max(b) == 255
    assert tuning.light_rgb(c, now=tuning.RAINBOW_PERIOD) == a  # goes round
    c.buttons["G3"], c.hold["G2"] = "none", "B"
    assert tuning.stops_own_jobs(c)
    c.hold["G2"] = "none"
    c.light_mode = "rainbow"
    assert tuning.light_rgb(c, now=0.0) == (round(255 * c.light_brightness), 0, 0)


def test_a_pick_made_in_a_game_ends_when_it_closes(tmp_path, monkeypatch):
    path = tmp_path / "buff-choice"
    monkeypatch.setattr(status.choice, "__defaults__", (path,))
    monkeypatch.setattr(status.choice_game, "__defaults__", (path,))
    monkeypatch.setattr(status.choose, "__defaults__", (path, "running"))
    (tmp_path / "buff-status.json").write_text('{"game": "379720"}')
    status.choose(status.DEFAULT)
    assert status.choice() == status.DEFAULT and status.choice_game() == "379720"
    assert driver.chosen_path("379720") == tuning.CONFIG_PATH  # still in the game
    driver.chosen_path(None)  # the game closed
    assert status.choice() == status.AUTO
    (tmp_path / "buff-status.json").write_text('{"game": null}')
    status.choose(status.DEFAULT)  # picked on the desktop: stays
    driver.chosen_path("379720")
    assert status.choice() == status.DEFAULT and status.choice_game() is None


def test_sound_follows_the_headset_jack(monkeypatch):
    from buff import audio
    monkeypatch.setattr(audio, "serial", lambda fn, wait=0: fn())
    s = _session_with(tuning.Config(switch_audio=True))
    calls = []
    s.switch_to_headset = lambda: calls.append("headset (connected)")
    s.apply_audio = lambda: calls.append("headset")
    s.restore_audio = lambda wait=False: calls.append("speakers")
    out = bytes([6]) + bytes(10) + bytes([0x80]) + bytes(4)
    plugged = out[:15] + bytes([0x80])
    s.watch_headset(plugged)       # connecting with it in: switched once it's known
    s.watch_headset(plugged)
    s.watch_headset(out)           # pulled out: back to the speakers
    s.watch_headset(out)
    s.watch_headset(plugged)       # back in: the headset again
    assert calls == ["headset (connected)", "speakers", "headset"]
    s.cfg = tuning.Config(switch_audio=False)
    s.watch_headset(out)
    assert calls[-1] == "headset"  # the setting is off: leave sound alone
    s2 = _session_with(tuning.Config(switch_audio=True))
    s2.switch_to_headset = lambda: calls.append("headset (connected)")
    s2.restore_audio = lambda wait=False: calls.append("speakers")
    calls.clear()
    s2.watch_headset(out)          # connecting with nothing plugged in: nothing at all
    assert calls == [] and s2.headset_plugged is False


def test_headset_found_unplugged_while_switching_is_undone(monkeypatch):
    from buff import audio, driver
    s = _session_with(tuning.Config(switch_audio=True))
    calls = []
    monkeypatch.setattr(driver, "follow_sound", lambda cfg=None: None)
    monkeypatch.setattr(driver, "apply_mic_filter", lambda cfg: None)
    monkeypatch.setattr(audio, "background", lambda fn, *a: fn(*a))
    monkeypatch.setattr(audio, "serial", lambda fn, wait=0: fn())
    monkeypatch.setattr(audio, "apply_sidetone", lambda *a: None)
    monkeypatch.setattr(audio, "sink", lambda *a: audio.SINK_PREFIX + "x")
    monkeypatch.setattr(audio, "source", lambda: None)
    monkeypatch.setattr(audio, "defaults", lambda: ("speakers", "desk_mic"))
    monkeypatch.setattr(audio, "remember", lambda d: None)
    def switch(out, mic):
        calls.append(out)
        s.headset_plugged = False  # the first message arrives, saying nothing is plugged in
    monkeypatch.setattr(audio, "set_defaults", switch)
    s.restore_audio = lambda wait=False: calls.append("speakers")
    s.cfg = tuning.Config(switch_audio=True, sidetone=-1)
    s.headset_plugged = True  # in when it connected, pulled out while switching
    s.apply_audio()
    assert calls == [audio.SINK_PREFIX + "x", "speakers"]


def _audio_fakes(monkeypatch, calls):
    from buff import audio
    monkeypatch.setattr(driver, "follow_sound", lambda cfg=None: None)
    monkeypatch.setattr(driver, "apply_mic_filter", lambda cfg: None)
    monkeypatch.setattr(audio, "serial", lambda fn, wait=0: fn())
    monkeypatch.setattr(audio, "apply_sidetone", lambda *a: None)
    monkeypatch.setattr(audio, "sink", lambda *a: audio.SINK_PREFIX + "x")
    monkeypatch.setattr(audio, "source", lambda: None)
    monkeypatch.setattr(audio, "defaults", lambda: ("speakers", "desk_mic"))
    monkeypatch.setattr(audio, "remember", lambda d: None)
    monkeypatch.setattr(audio, "set_defaults", lambda out, mic: calls.append(out))


def test_connecting_without_a_headset_leaves_the_sound_alone(monkeypatch):
    """It used to switch to the controller's headset as it connected, then hear "nothing
    plugged in" a moment later and switch back: the sound jumped on every connect."""
    calls = []
    _audio_fakes(monkeypatch, calls)
    s = _session_with(tuning.Config(switch_audio=True, sidetone=-1))
    s.apply_audio()  # connecting: the jack isn't known yet
    out = bytes([6]) + bytes(10) + bytes([0x80]) + bytes(4)
    s.watch_headset(out)  # first message: nothing plugged in
    assert calls == [] and not getattr(s, "audio_before", None)


def test_connecting_with_a_headset_switches_once_it_is_known(monkeypatch):
    from buff import audio
    calls = []
    _audio_fakes(monkeypatch, calls)
    s = _session_with(tuning.Config(switch_audio=True, sidetone=-1))
    s.apply_audio()
    assert calls == []
    plugged = bytes([6]) + bytes(10) + bytes([0x80]) + bytes(3) + bytes([0x80])
    s.watch_headset(plugged)
    assert calls == [audio.SINK_PREFIX + "x"]


def test_a_controller_that_never_reports_its_jack_switches_on_connecting(monkeypatch):
    from buff import audio
    calls = []
    _audio_fakes(monkeypatch, calls)
    s = _session_with(tuning.Config(switch_audio=True, sidetone=-1))
    s.decoder.headset_bit = None
    s.apply_audio()
    assert calls == [audio.SINK_PREFIX + "x"]


def test_dropouts_warn_once_after_several(monkeypatch):
    from buff import driver, status
    told, shown = [], []
    monkeypatch.setattr(status, "notify", lambda title, body, urgent=False: told.append(title))
    monkeypatch.setattr(driver, "popup", lambda text: shown.append(text) or True)
    monkeypatch.setattr(driver, "DROPOUTS", [])
    monkeypatch.setitem(driver._DROPOUT_TOLD, "at", None)
    driver.dropout(0)
    driver.dropout(60)
    assert told == []
    driver.dropout(120)
    assert told == ["Buff: wireless keeps dropping"] and len(shown) == 1
    driver.dropout(180)  # not again within the hour
    assert len(told) == 1
    driver.dropout(3 * 3600)  # the old ones have aged out: one in the window
    assert len(told) == 1


def test_charge_nudge_only_when_low_and_unplugged(monkeypatch):
    from types import SimpleNamespace
    from buff import driver, status
    told = []
    monkeypatch.setattr(status, "notify", lambda title, body, urgent=False: told.append(body))
    pad = lambda **kw: SimpleNamespace(**{"battery": 20, "kind": "wireless", "charge": status.ON_BATTERY,
                                          "player_no": 1, "many": False, **kw})
    driver.charge_nudge([pad(battery=60), pad(charge=status.CHARGING), pad(kind="wired"), pad(battery=None)])
    assert told == []
    driver.charge_nudge([pad()])
    assert told and "20%" in told[0]


def test_weak_signal_popup_once_until_it_recovers(monkeypatch):
    from types import SimpleNamespace
    from buff import driver
    shown = []
    monkeypatch.setattr(driver, "popup", lambda text: shown.append(text) or True)
    sig = {"bars": 1, "words": "weak", "ms": 300, "missed": 3, "of": 20}
    se = SimpleNamespace(link_watch=SimpleNamespace(summary=lambda: sig), last_input=100.0,
                         many=False, player_no=1)
    check = lambda now: driver.Session.check_signal(se, now)
    check(110)
    check(115)
    assert len(shown) == 1
    sig["bars"] = 3
    check(120)
    sig["bars"] = 1
    check(125)
    assert len(shown) == 2
    se.last_input = 0.0  # not playing: no pop-up
    sig["bars"] = 3
    check(200)
    sig["bars"] = 1
    check(201)
    assert len(shown) == 2


def _mic_calls(monkeypatch):
    from buff import audio
    calls = []
    monkeypatch.setattr(audio, "background", lambda fn, *a: fn(*a))
    monkeypatch.setattr(audio, "mic_jobs", lambda f, **kw: f())
    monkeypatch.setattr(audio, "muted", lambda *args: False)
    monkeypatch.setattr(audio, "source", lambda: "alsa_input.usb-Scuf_Gaming_x")
    monkeypatch.setattr(audio, "set_muted", lambda kind, name, on: calls.append(on))
    return calls


def test_connecting_never_unmutes_a_mic_the_person_muted(monkeypatch):
    """Without push to talk, a controller waking up or reconnecting after a dropout used
    to switch a muted mic back on."""
    calls = _mic_calls(monkeypatch)
    monkeypatch.setitem(driver._PTT, "on", False)
    cfg = tuning.Config()
    assert not tuning.uses_ptt(cfg)
    for _ in range(3):  # connects, drops out, reconnects...
        driver.ptt_on_connect(cfg)
    assert calls == []


def test_connecting_with_push_to_talk_mutes_the_new_mic(monkeypatch):
    calls = _mic_calls(monkeypatch)
    cfg = tuning.Config(buttons={"PADDLE_L1": "audio:ptt"})
    assert tuning.uses_ptt(cfg)
    monkeypatch.setitem(driver._PTT, "on", True)  # already on for the controller before
    driver.ptt_on_connect(cfg)
    assert calls == [True] and driver._PTT["on"]
    # push to talk switched off later: Buff lets go of the mute it made
    driver.apply_ptt(tuning.Config())
    assert calls == [True, False]


def test_notifications_never_hold_up_the_controller(monkeypatch):
    """The driver's loop sends notifications (low battery, dropouts, shortcuts); a slow
    notification service used to stall the pad for up to 5 seconds."""
    import threading
    from buff import status
    release, started = threading.Event(), threading.Event()

    def slow(*a):
        started.set()
        release.wait(5)
    monkeypatch.setattr(status, "_notify", slow)
    import time
    t = time.monotonic()
    status.notify("Buff", "battery low")
    assert time.monotonic() - t < 0.5
    assert started.wait(2)
    release.set()


def test_sound_jobs_run_one_at_a_time_in_order():
    """A controller leaving stops the sound chain; one connecting starts it. Run side by
    side, a late stop could undo the start."""
    import threading
    import time
    from buff import audio
    done, running, overlap = [], [0], []
    lock = threading.Lock()

    def job(name, pause):
        def run():
            with lock:
                running[0] += 1
                overlap.append(running[0])
            time.sleep(pause)
            done.append(name)
            with lock:
                running[0] -= 1
        return run
    audio.serial(job("stop chain", 0.05))
    audio.serial(job("start chain", 0.0))
    audio.serial(job("sidetone", 0.0), wait=5)
    assert done == ["stop chain", "start chain", "sidetone"]
    assert max(overlap) == 1


def test_a_failed_job_does_not_stop_the_queue():
    from buff import audio
    done = []
    audio.serial(lambda: 1 / 0)
    audio.serial(lambda: done.append(1), wait=5)
    assert done == [1]


def test_half_made_session_closes_what_it_opened(monkeypatch, tmp_path):
    """Opening a controller that fails part way (it vanished mid-setup) is retried every
    couple of seconds: each try used to leave files and a thread behind."""
    from buff import device
    node = tmp_path / "hidraw9"
    node.write_bytes(b"")
    match = types.SimpleNamespace(decoder=v2_decoder(), connection="wired", reason="")
    monkeypatch.setattr(device, "classify", lambda n: match)
    monkeypatch.setattr(device, "command_hidraw", lambda n: None)
    monkeypatch.setattr(driver, "Motors", lambda n: (_ for _ in ()).throw(OSError("no rumble")))

    def vanished(*a):
        raise OSError("No such device")
    monkeypatch.setattr(device, "find_gamepad", vanished)
    opened = []
    real_open = os.open
    monkeypatch.setattr(driver.os, "open", lambda *a: opened.append(real_open(*a)) or opened[-1])
    import pytest
    with pytest.raises(OSError):
        driver.Session(str(node), None, tuning.Config())
    assert opened
    for fd in opened:
        with pytest.raises(OSError):
            os.fstat(fd)  # closed again


def test_driver_keeps_running_through_unexpected_errors(monkeypatch):
    """A bug in a side feature (battery estimate, a damaged profile, drawing the pad)
    used to stop the driver; systemd restarted it into the same error every few seconds,
    and with the hide rule games had no controller at all."""
    monkeypatch.setattr(driver, "_TROUBLE", {"told": False})
    told = []
    monkeypatch.setattr(driver.status, "notify", lambda title, body, urgent=False: told.append(title))
    seen, made, during, first, pads = run_players(monkeypatch, {
        3: [("add", "/dev/hidrawB")]}, look_at=99, stop_at=12,
        bugs=("battery", "render", "game"))
    assert {1, 2} in seen  # both controllers still came and were served
    assert not made["/dev/hidrawA"].closed or seen[-1]  # never torn down by the bug
    # said once, not every loop (other notices, like a missing sound command, may come too)
    assert told.count("Buff hit a problem") == 1


def test_trouble_is_logged_once_a_minute_per_place(monkeypatch, caplog):
    monkeypatch.setattr(driver, "_TROUBLE", {"told": True})
    import logging
    with caplog.at_level(logging.ERROR, logger="buff"):
        for t in (0, 10, 30, 59):
            try:
                raise ValueError("x")
            except ValueError:
                driver.trouble("player 1", now=1000 + t)
        try:
            raise ValueError("x")
        except ValueError:
            driver.trouble("player 1", now=1061)
            driver.trouble("main loop", now=1061)
    assert len(caplog.records) == 3


def test_a_second_driver_refuses_to_start(monkeypatch):
    """Two drivers (the service and one started by hand) would fight over the controller
    and make two virtual pads. The second fails, so systemd retries until it's free."""
    from buff import programs
    monkeypatch.setattr(programs, "only_one", lambda name, folder=None: name != "driver")
    made = []
    monkeypatch.setattr(driver, "make_devices", lambda m: made.append(1))
    assert driver.main() == 1 and not made


class ModeCommands:
    """The controller's command channel, as far as its mode goes."""

    def __init__(self, mode):
        self.mode_now, self.log = mode, []

    def mode(self):
        return self.mode_now

    def software_mode(self):
        self.mode_now = 2
        self.log.append("software")

    def hardware_mode(self):
        self.mode_now = 1
        self.log.append("hardware")

    def open_lights(self):
        self.log.append("open")

    def write_lights(self, frame):
        self.log.append("write")


def test_light_comes_back_after_the_controller_resets_to_hardware_mode():
    """After a suspend and resume the controller is back in hardware mode while Buff
    still thinks it shows Buff's light: it must notice and set it again."""
    s = _session_with(tuning.Config(light_mode="colour", light_colour="#ff0000"))
    s.commands = ModeCommands(1)
    s.soft, s.shown_light = True, ((255, 0, 0),)  # what Buff believes
    s.check_mode(100.0, resumed=True)
    assert s.commands.log == ["software", "open", "write"] and s.soft
    s.commands.log.clear()
    s.check_mode(110.0)  # within 30 s: not asked again
    assert s.commands.log == []


def test_controller_left_in_software_mode_gets_its_own_light_back():
    s = _session_with(tuning.Config(light_mode="controller"))
    s.commands = ModeCommands(2)  # left there by another program, or a crash
    s.soft = False
    s.check_mode(100.0)
    assert s.commands.log == ["hardware"] and not s.soft


def test_waking_from_sleep_is_noticed_once(monkeypatch):
    clocks = {"boot": 1000.0, "mono": 900.0}
    monkeypatch.setattr(driver.time, "clock_gettime",
                        lambda c: clocks["boot"] if c == driver.time.CLOCK_BOOTTIME else clocks["mono"])
    monkeypatch.setitem(driver._CLOCKS, "gap", None)
    assert not driver.woke_up()
    clocks["boot"] += 1; clocks["mono"] += 1
    assert not driver.woke_up()
    clocks["boot"] += 3600; clocks["mono"] += 5  # an hour asleep
    assert driver.woke_up()
    assert not driver.woke_up()


def test_a_failing_checks_stage_leaves_the_status_note_and_input_working(monkeypatch):
    """Each stage of the loop runs on what was set before the loop, never on a name only
    an earlier (failed) stage sets: otherwise one bug becomes a second one in every pass."""
    import types
    where = []
    monkeypatch.setattr(driver, "trouble", lambda w, now=None: where.append(w))

    def broken():
        raise RuntimeError("surprise in the checks")
    monkeypatch.setattr(driver.status, "FIND_PATH", types.SimpleNamespace(exists=broken))
    seen, made, during, first, pads = run_players(monkeypatch, {}, look_at=99, stop_at=8)
    assert where and set(where) == {"checks"}  # not "status note", not "input"
    assert seen  # the status note still went out


def test_mode_check_waits_while_the_controller_is_in_use():
    s = _session_with(tuning.Config(light_mode="colour", light_colour="#ff0000"))
    s.commands = ModeCommands(1)
    s.soft, s.shown_light, s.last_input = True, ((255, 0, 0),), 99.5
    s.check_mode(100.0)  # pressed half a second ago: don't ask now
    assert s.commands.log == []
    s.check_mode(103.0)  # a quiet moment
    assert s.commands.log[0] == "software"


def test_nothing_stays_held_when_the_clean_up_goes_wrong(monkeypatch):
    """Unplugged mid-game with a trigger held: if an early clean-up step failed (the
    sound, the menu), the pad was never reset and the game kept seeing the trigger."""
    import types
    s = _session_with(tuning.Config())
    done = []
    s.pad = types.SimpleNamespace(neutral=lambda: done.append("pad"))
    s.kbd = types.SimpleNamespace(release_all=lambda: done.append("keys"))
    s.desktop = types.SimpleNamespace(mouse=types.SimpleNamespace(
        release=lambda: done.append("mouse")))
    s.link_watch, s.motors, s.hidden = None, None, None

    def broken():
        raise RuntimeError("surprise")

    def gone():
        raise OSError(19, "No such device")
    s.menu_close = broken
    s._close_sound = lambda wait=True: broken()
    s.commands = types.SimpleNamespace(hardware_mode=gone, close=lambda: done.append("commands"))
    s.soft = True
    s.fd = 12345
    closed = []
    monkeypatch.setattr(driver.os, "close", lambda fd: closed.append(fd))
    s.close(wait=False)
    assert done[:3] == ["pad", "mouse", "keys"]  # before anything that could fail
    assert "commands" in done
    assert closed.count(12345) == 1  # and the controller itself was let go of
    # (only this one counted: a sound job left by another test may close its own pipes)


def test_a_failing_clean_up_still_forgets_the_controller(monkeypatch):
    """Otherwise every pass reads the dead controller and fails again, for ever."""
    where = []
    monkeypatch.setattr(driver, "trouble", lambda w, now=None: where.append(w))
    seen, made, during, first, pads = run_players(monkeypatch, {
        3: [("remove", "/dev/hidrawA")]}, look_at=99, stop_at=10, bugs=("close",))
    assert where == ["input"]  # once, when it went; not on every pass after


def test_the_driver_rests_while_no_controller_is_connected(monkeypatch):
    """20 wake-ups a second with nothing connected cost a laptop battery for nothing."""
    waits = []
    run_players(monkeypatch, {3: [("remove", "/dev/hidrawA")]}, look_at=99, stop_at=9,
                waits=waits)
    assert waits[1] == 0.05  # a controller: quick to answer it
    assert waits[-1] == driver.IDLE_WAIT == 0.5  # none: rests


class TimerCommands(ModeCommands):
    """A controller's sleep timer, as the commands see it."""

    def __init__(self, mode=1, on=True, ms=15 * 60000):
        super().__init__(mode)
        self.timer = (on, ms)

    def sleep_timer(self):
        return self.timer

    def sleep_minutes(self):
        return round(self.timer[1] / 60000) if self.timer[0] else None

    def set_sleep_ms(self, on, ms, soft=False):
        self.timer = (on, ms if on else self.timer[1])
        self.log.append(("timer", on, ms))


def _wireless(tmp_path, monkeypatch, cfg=None):
    monkeypatch.setattr(driver, "SLEEP_RESTORE", tmp_path / "sleep-before-off.json")
    s = _session_with(cfg or tuning.Config(light_mode="colour", light_colour="#ff0000"))
    s.kind, s.commands = "wireless", TimerCommands(on=True, ms=20 * 60000)
    return s


def test_switching_off_sets_a_short_timer_and_puts_the_real_one_back(tmp_path, monkeypatch):
    s = _wireless(tmp_path, monkeypatch)
    s.soft, s.shown_light = True, ((255, 0, 0),)
    assert s.power_off(100.0)
    assert s.commands.timer == (True, driver.OFF_TIMER_MS)
    assert not s.soft and "hardware" in s.commands.log  # it only sleeps in its own mode
    assert s.power_off(101.0)  # pressed twice: the real timer is still the one saved
    # it switched off; next time it connects, the driver puts the real timer back
    s2 = _wireless(tmp_path, monkeypatch, tuning.Config(sleep=-1))  # "leave it as it is"
    s2.commands.timer = (True, driver.OFF_TIMER_MS)
    s2.apply_sleep()
    assert s2.commands.timer == (True, 20 * 60000)
    assert not driver.SLEEP_RESTORE.exists()


def test_picked_up_again_it_stays_on(tmp_path, monkeypatch):
    s = _wireless(tmp_path, monkeypatch)
    told = []
    monkeypatch.setattr(driver.status, "notify", lambda title, body, urgent=False: told.append(title))
    s.power_off(100.0)
    s.off_check(110.0)
    assert s.commands.timer == (True, driver.OFF_TIMER_MS)  # still waiting
    s.off_check(100.0 + driver.OFF_WAIT + 1)
    assert s.commands.timer == (True, 20 * 60000) and told == ["Controller stayed on"]


def test_on_the_cable_it_stays_on(tmp_path, monkeypatch):
    s = _wireless(tmp_path, monkeypatch)
    s.kind = "wired"
    assert not s.power_off(100.0)
    assert s.commands.timer == (True, 20 * 60000) and not driver.SLEEP_RESTORE.exists()


@pytest.mark.parametrize("saved, back", [
    ('{"on": false, "ms": 0}', (False, 20 * 60000)),     # never sleeps: kept that way
    ('{"on": true, "ms": 5000}', (True, 15 * 60000)),    # never a short one put back
    ("garbage", (True, 15 * 60000)),                     # damaged: a sensible timer
    ('{"on": "yes", "ms": "x"}', (True, 15 * 60000)),
])
def test_a_saved_timer_is_put_back_sensibly(tmp_path, monkeypatch, saved, back):
    s = _wireless(tmp_path, monkeypatch, tuning.Config(sleep=-1))
    driver.SLEEP_RESTORE.write_text(saved)
    s.apply_sleep()
    assert s.commands.timer == back and not driver.SLEEP_RESTORE.exists()


class ChargeCommands:
    def __init__(self, code):
        self.code, self.asked, self.reads = code, [], 0

    def charge_state(self, timeout=1.0):
        self.asked.append(timeout)
        return self.code

    def battery(self):
        self.reads += 1
        return 50, self.code


def _charging_session(code=2):
    s = _session_with(tuning.Config())
    s.kind, s.commands = "wireless", ChargeCommands(code)
    s.next_battery, s.many, s.warned = 0.0, False, False
    s.battery, s.charge = None, 0  # as a session starts
    s.busy = lambda: False
    s.player_no = 2  # (player 1 also learns the drain rate: not what's tested here)
    s.last_input = -100.0  # put down: not mid-play
    s.poll_battery(0.0)  # the first read, on connecting
    return s


def test_plugging_in_while_wireless_shows_charging_within_seconds():
    """The cable doesn't reconnect a wireless controller, so the once-a-minute read
    could take up to a minute to show charging."""
    s = _charging_session(code=2)
    assert s.commands.reads == 1 and s.charge == 2
    s.commands.code = 1  # the cable goes in
    s.watch_charge(3.0)
    assert s.commands.reads == 2 and s.charge == 1  # read in full at once
    assert s.commands.asked == [driver.Session.CHARGE_WAIT]  # and never waited long
    s.watch_charge(4.0)  # within 3 s: not asked again
    assert len(s.commands.asked) == 1
    s.watch_charge(6.5)  # same state: no full read
    assert s.commands.reads == 2


def test_charging_check_stays_out_of_the_way():
    s = _charging_session(code=2)
    s.busy = lambda: True  # a macro or turbo playing
    s.watch_charge(3.0)
    assert s.commands.asked == []
    s.busy = lambda: False
    s.kind = "wired"  # on the cable it reconnects anyway
    s.watch_charge(6.0)
    assert s.commands.asked == []
    s.kind = "wireless"
    s.commands.code = None  # no answer in time (a weak signal): nothing changes
    s.watch_charge(9.0)
    assert s.commands.reads == 1 and s.charge == 2


def test_mid_play_the_controller_is_asked_nothing_that_can_wait():
    """Each question stalls the input until the answer comes: 65-100 ms through the
    wireless receiver, felt as a stick hitch every 3 s. They wait for a pause in play."""
    s = _charging_session(code=2)  # (the first read, on connecting, isn't held back)
    assert s.commands.reads == 1
    s.last_input = 60.9  # sticks moving
    s.watch_charge(61.0)
    assert s.commands.asked == []
    assert s.poll_battery(61.0) is False and s.commands.reads == 1  # due, but not mid-play
    s.last_input = 62.0  # put down at 62 s
    s.watch_charge(63.0)  # only 1 s still: not yet a pause
    assert s.commands.asked == []
    s.commands.code = 1  # charging
    s.watch_charge(64.5)  # a pause: asked at once, not 3 s later
    assert s.commands.asked == [driver.Session.CHARGE_WAIT] and s.charge == 1
    assert s.commands.reads == 2  # and the full read with it


def test_an_overdue_battery_read_happens_even_mid_play():
    """Hours of play without a pause mustn't hide a flat battery."""
    s = _charging_session(code=2)
    s.last_input = 10_000.0  # never put down
    assert s.poll_battery(300.0) is False and s.commands.reads == 1
    s.poll_battery(0.0 + driver.Session.BATTERY_OVERDUE)  # ten minutes since the last read
    assert s.commands.reads == 2
    s.poll_battery(0.0 + driver.Session.BATTERY_OVERDUE + 61)  # and the clock starts again
    assert s.commands.reads == 2


def test_background_work_runs_50_times_a_second_not_on_every_message(monkeypatch):
    """The controller repeats its state about 1000 times a second; running the settings,
    device and battery checks on each of those passes was most of the driver's CPU."""
    looks = []
    monkeypatch.setattr(driver, "woke_up", lambda: looks.append(1) or False)  # every pass of it
    run_players(monkeypatch, {}, look_at=999, stop_at=1000, step=0.001)  # 1000 passes, 1 s
    assert 40 <= len(looks) <= 55, len(looks)


def test_a_mouse_click_is_let_go_when_the_controller_goes(monkeypatch):
    """Keyboard-and-mouse mode clicks the virtual mouse too, but only desktop mode's
    mouse was let go of: a controller lost mid-click left the left button held down on
    the desktop. (Found by a stress test: once in 12,000 random setups.)"""
    import types
    s = _session_with(tuning.Config(kbm=True))
    released = []
    s.mouse = types.SimpleNamespace(release=lambda: released.append("mouse"))
    s.desktop, s.kbd, s.link_watch, s.motors, s.hidden, s.commands = None, None, None, None, None, None
    s.kbm_on = True
    s.pad = types.SimpleNamespace(neutral=lambda: None)
    s.menu_close = lambda: None
    s._close_sound = lambda wait=True: None
    monkeypatch.setattr(driver.os, "close", lambda fd: None)
    s.fd = 12345
    s.close(wait=False)
    assert released == ["mouse"]


def test_a_too_short_reply_counts_as_no_reply():
    """Every command reads up to 8 bytes into its reply; a shorter one used to raise
    IndexError, which no caller expects (starting a session would fail, again and
    again). Found by a stress test with a badly answering controller."""
    import socket
    import threading
    from buff import control
    ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    ours.setblocking(False)

    def answer():
        while True:
            try:
                req = theirs.recv(128)
            except OSError:
                return
            if not req:
                return
            theirs.send(bytes([1, 0, req[2], 0, 7]))  # status ok, then too little
    threading.Thread(target=answer, daemon=True).start()
    c = control.Commands.__new__(control.Commands)
    c.fd, c.link, c.events = ours.fileno(), 0x09, []
    try:
        assert c.charge_state(0.1) is None
        with pytest.raises(control.CommandError):
            c.request([control.GET, control.PROP_FIRMWARE, 0], timeout=0.1)
    finally:
        ours.close(); theirs.close()


def test_a_controller_switched_on_while_looked_for_is_buzzed(monkeypatch):
    """Find my controller can't reach one that's off: the app asks the driver to wait,
    and the next controller to come on buzzes and flashes at once. One that goes is
    remembered, with its battery, for the Find box."""
    waited = []
    monkeypatch.setattr(driver.status, "found_it",
                        lambda name, real=status.found_it: (waited.append(1), real(name)))
    status.wait_to_find(600, ["045e:0b13"])  # looking for the Xbox pad: the SCUF is left alone
    try:
        run_players(monkeypatch, {}, look_at=99, stop_at=4)
        assert waited == [] and status.waiting_for() == ["045e:0b13"]
        status.wait_to_find(600, ["1b1c:3a08"])  # looking for the SCUF
        run_players(monkeypatch, {5: [("remove", "/dev/hidrawA")]}, look_at=99, stop_at=8)
    finally:
        status.FIND_WAIT_PATH.unlink(missing_ok=True)
    assert waited == [1]  # the lost one, coming on, was buzzed, and the wait is over
    gone = status.last_seen()["1b1c:3a08"]
    assert gone["name"] == "SCUF Envision Pro V2" and gone["battery"] == 80 and gone["at"] > 0


def test_a_press_stops_the_finding_buzz():
    s = _session_with(tuning.Config())
    s.find(100.0)
    s.found_by({"A"}, 100.2)  # the press that woke it, likely: keep going
    assert s.finding_until == 110.0
    s.found_by(set(), 103.0)
    assert s.finding_until == 110.0
    s.found_by({"A"}, 103.0)
    assert s.finding_until == 103.0  # found: stops (find_tick puts the light back)


def test_a_scuf_switched_off_by_buff_is_taken_at_once(monkeypatch):
    """Switch off leaves a SCUF with a 5-second sleep timer, put back when it next
    connects. Joining as player 2 after the usual 3-second wait, it was found too late:
    it had switched itself off again (seen 14 Dec, 20:29)."""
    schedule = {3: [("add", "/dev/hidrawB")]}
    seen, *_ = run_players(monkeypatch, dict(schedule), look_at=99, stop_at=5)
    assert {1, 2} not in seen  # the usual: still waiting, two seconds after it appeared
    driver.SLEEP_RESTORE.parent.mkdir(parents=True, exist_ok=True)
    driver.SLEEP_RESTORE.write_text('{"on": true, "ms": 900000}')
    try:
        seen, *_ = run_players(monkeypatch, dict(schedule), look_at=99, stop_at=5)
    finally:
        driver.SLEEP_RESTORE.unlink(missing_ok=True)
    assert {1, 2} in seen  # taken at once, to put its timer back


def test_ordinary_buttons_in_software_mode_messages_are_not_unknown(caplog):
    """In software mode the key message carries the ordinary buttons too (bits 0-17):
    20 minutes of play logged 1,676 "unknown key bits" lines, nearly all the A button."""
    import logging
    s = _session_with(tuning.Config())
    msgs = [bytes([3, 0, 2]) + (1 << 5).to_bytes(4, "little"),             # A
            bytes([3, 0, 2]) + ((1 << 5) | (1 << 26)).to_bytes(4, "little"),  # A and G1
            bytes([3, 0, 2]) + (1 << 31).to_bytes(4, "little")]            # something new
    s.commands = types.SimpleNamespace(read_events=lambda: msgs)
    s.last = None
    with caplog.at_level(logging.INFO, logger="buff"):
        s.read_keys()
    said = [r.getMessage() for r in caplog.records if "unknown key bits" in r.getMessage()]
    assert said == ["software mode: unknown key bits 0x80000000"]
    assert s.soft_pressed == set()  # (the last message: G1 let go)


@pytest.mark.parametrize("press,rt,click", [
    ({"A"}, 0, E.BTN_LEFT), (set(), 1023, E.BTN_LEFT),
    ({"B"}, 0, E.BTN_RIGHT), ({"X"}, 0, E.BTN_MIDDLE),
])
def test_desktop_click_hold_and_release(press, rt, click):
    from buff import extras
    s = _driving(tuning.Config())
    s.mouse = extras.VirtualMouse(FakeUI())
    s.desktop = extras.Desktop(s.mouse)
    s.state = report.State(pressed=press, rt=rt)
    s.render(1.)
    assert s.mouse.down == {click}
    s.render(1.01)  # held: still down, not clicked again
    assert s.mouse.down == {click}
    assert [ev for ev in s.mouse.ui.events if ev[:2] == (E.EV_KEY, click)] == [(E.EV_KEY, click, 1)]
    s.state = report.State()
    s.render(1.02)
    assert not s.mouse.down
    assert (E.EV_KEY, click, 0) in s.mouse.ui.events


def test_settings_reload_preserves_manual_output(monkeypatch):
    from buff import audio
    calls = []
    _audio_fakes(monkeypatch, calls)
    s = _session_with(tuning.Config(switch_audio=True, sidetone=-1))
    s.headset_plugged = True
    s.apply_audio()
    monkeypatch.setattr(audio, "defaults", lambda: (driver.eq.NODE, "desk_mic"))
    monkeypatch.setattr(driver.eq, "target", lambda: "bluetooth")
    monkeypatch.setattr(audio, "to_restore", lambda before: before)
    s.apply_audio()
    assert calls == [audio.SINK_PREFIX + "x"]
    s.restore_audio()
    assert calls[-1] is None
