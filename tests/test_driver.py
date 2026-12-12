from evdev import ecodes as E

from buff import report, tuning
from buff.pad import VirtualPad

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
    assert report.parse(PADDLE).pressed == {"DLEFT", "PADDLE_L2"}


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
