"""Any gamepad Linux knows: Xbox, PlayStation, Switch Pro, 8BitDo and the rest.

SCUF controllers are read raw (see device and layout). Every other gamepad is read through
the input device Linux makes for it (/dev/input/eventN), which already names its buttons.
Buff only takes one over when the person says so (`chosen`): until then it's left as Linux
sees it, so nobody who only wanted Steam's handling is surprised.

Linux's drivers disagree on two things, so they're looked up by driver:
  - which code is the top face button: Xbox pads (xpad) send BTN_X (0x133) for X, on the
    left, while PlayStation and most others send it for the top button (BTN_NORTH);
  - the old hid-sony driver puts the right stick on Z/RZ and the triggers on RX/RY.
A layout taught with Tools → Check the button layout always wins.
"""

from __future__ import annotations

import glob
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from buff import report

EV_SYN, EV_KEY, EV_ABS, EV_FF = 0x00, 0x01, 0x03, 0x15
SYN_REPORT, SYN_DROPPED = 0, 3
ABS_X, ABS_Y, ABS_Z, ABS_RX, ABS_RY, ABS_RZ = 0x00, 0x01, 0x02, 0x03, 0x04, 0x05
ABS_HAT0X, ABS_HAT0Y = 0x10, 0x11
BTN_SOUTH, BTN_EAST, BTN_C, BTN_NORTH, BTN_WEST = 0x130, 0x131, 0x132, 0x133, 0x134
FF_RUMBLE = 0x50
BUS_BLUETOOTH = 0x05

# Linux's button codes -> Buff's names (BTN_NORTH and BTN_WEST are decided per driver)
BUTTONS = {
    BTN_SOUTH: "A", BTN_EAST: "B", 0x136: "LB", 0x137: "RB", 0x13A: "VIEW", 0x13B: "MENU",
    0x13C: "HOME", 0x13D: "LS", 0x13E: "RS",
    0x220: "DUP", 0x221: "DDOWN", 0x222: "DLEFT", 0x223: "DRIGHT",
    # back paddles (Xbox Elite and others): left upper, right upper, left lower, right lower
    0x224: "PADDLE_L1", 0x225: "PADDLE_R1", 0x226: "PADDLE_L2", 0x227: "PADDLE_R2",
    167: "SHARE",   # KEY_RECORD: the Share button on Xbox Series pads (xpad)
}
CAPTURE = 0x135  # BTN_Z: the Capture button on Switch pads (hid-nintendo)
DIGITAL_TRIGGERS = {0x138: "LT", 0x139: "RT"}  # pads whose triggers are only on or off
# Drivers that send BTN_X (0x133) for the X button on the left, as Xbox pads label it:
# xpad (USB), hid-microsoft (Bluetooth, matches xpad since Linux 5.19) and xpadneo.
# Everyone else follows Linux's gamepad rules: by position (BTN_NORTH is the top button).
LEGACY_XY = {"xpad", "microsoft", "xpadneo"}
# A PlayStation 4 pad on hid-sony (before Linux 5.12 moved it to hid-playstation) has its
# right stick on Z/RZ and the triggers on RX/RY. hid-sony's PS3 pads are standard.
OLD_SONY_PS4 = {0x05C4, 0x09CC, 0x0BA0}

CHOICES = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "buff" / "controllers.json"


def is_gamepad(keys: set[int], axes: set[int]) -> bool:
    return BTN_SOUTH in keys and ABS_X in axes and ABS_Y in axes


def ident(vendor: int, product: int) -> str:
    return f"{vendor:04x}:{product:04x}"


# ---- the person's choice: use it with Buff or leave it ----------------------------------

def choices(path: Path = CHOICES) -> dict[str, bool]:
    from buff.files import read_json
    return {k: v for k, v in read_json(path).items() if isinstance(v, bool)}


def chosen(vendor: int, product: int, path: Path = CHOICES) -> bool | None:
    """True: drive it. False: leave it. None: not asked yet."""
    return choices(path).get(ident(vendor, product))


def choose(vendor: int, product: int, use: bool, path: Path = CHOICES) -> None:
    import json
    from buff.files import read_json
    now = read_json(path)  # (pins and all)
    now[ident(vendor, product)] = use
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(now, indent=1))
    os.replace(tmp, path)


def forget(ids: str, path: Path = CHOICES) -> None:
    """Forget a controller: its choice and any settings pinned to it. If it's on, Buff lets
    go of it and asks again, as for one never seen."""
    import json
    from buff.files import read_json
    data = read_json(path)
    data.pop(ids, None)
    if isinstance(data.get("pins"), dict):
        data["pins"].pop(ids, None)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    os.replace(tmp, path)


def pins(path: Path = CHOICES) -> dict[str, str]:
    """Controllers given their own settings: ids -> a profile's id, used whatever game runs
    (say, a friend's pad), while the others follow the game."""
    from buff.files import read_json
    raw = read_json(path).get("pins")
    return {k: v for k, v in raw.items() if isinstance(v, str)} if isinstance(raw, dict) else {}


def pin(ids: str, profile: str | None, path: Path = CHOICES) -> None:
    """Give a controller (any make, SCUF too) its own settings; None: follow the game."""
    import json
    from buff.files import read_json
    data = read_json(path)
    now = pins(path)
    if profile:
        now[ids] = profile
    else:
        now.pop(ids, None)
    data["pins"] = now
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    os.replace(tmp, path)


# ---- reading it ---------------------------------------------------------------------------

@dataclass
class Axis:
    lo: int
    hi: int

    def stick(self, v: int) -> int:
        """-32768..32767, centred, whatever the device's own range."""
        span = self.hi - self.lo
        if span <= 0:
            return 0
        x = (v - self.lo) / span * 65535 - 32768
        return max(-32768, min(32767, round(x)))

    def trigger(self, v: int) -> int:
        span = self.hi - self.lo
        if span <= 0:
            return 0
        return max(0, min(1023, round((v - self.lo) / span * 1023)))


@dataclass
class Decoder:
    """Linux's events for one gamepad -> Buff's State, one snapshot per SYN_REPORT."""
    sticks: dict[int, tuple[str, int]]          # axis code -> ("LX", +1 or -1)
    triggers: dict[int, str]                    # axis code -> "LT"/"RT"
    buttons: dict[int, str]                     # key code -> Buff's name
    ranges: dict[int, Axis]
    hat: bool = False
    flipped: set = field(default_factory=set)   # trigger axes whose value falls as it's pulled
    hat_map: dict = field(default_factory=dict)  # taught: (axis, sign) -> d-pad direction
    state: report.State = field(default_factory=report.State)
    # (the same shape as layout.Decoder where caps looks at it)
    hat_buttons: list = field(default_factory=list)
    extras: list = field(default_factory=list)
    report_id: int = -1
    headset_bit: int | None = None

    def names(self) -> list[str]:
        out = set(self.buttons.values()) | set(self.triggers.values())
        if self.hat:
            out |= {"DUP", "DDOWN", "DLEFT", "DRIGHT"}
        out |= set(self.hat_map.values())
        return sorted(out - {"LT", "RT"})

    def event(self, etype: int, code: int, value: int) -> report.State | None:
        """Take one event; at the end of a group, the controller's state now."""
        st = self.state
        if etype == EV_KEY:
            name = self.buttons.get(code)
            if name in ("LT", "RT"):  # a digital trigger
                setattr(st, name.lower(), 1023 if value else 0)
            elif name:
                if value:
                    st.pressed.add(name)
                else:
                    st.pressed.discard(name)
        elif etype == EV_ABS:
            if code in self.sticks:
                name, sign = self.sticks[code]
                v = self.ranges[code].stick(value) if code in self.ranges else 0
                setattr(st, name.lower(), max(-32768, min(32767, v * sign)))
            elif code in self.triggers:
                v = self.ranges[code].trigger(value) if code in self.ranges else 0
                setattr(st, self.triggers[code].lower(), 1023 - v if code in self.flipped else v)
            elif any(c == code for c, _s in self.hat_map):
                for (c, sign), name in self.hat_map.items():
                    if c == code:
                        (st.pressed.add if value and (value > 0) == (sign > 0) else st.pressed.discard)(name)
            elif self.hat and code == ABS_HAT0X:
                st.pressed -= {"DLEFT", "DRIGHT"}
                if value:
                    st.pressed.add("DLEFT" if value < 0 else "DRIGHT")
            elif self.hat and code == ABS_HAT0Y:
                st.pressed -= {"DUP", "DDOWN"}
                if value:
                    st.pressed.add("DUP" if value < 0 else "DDOWN")
        elif etype == EV_SYN and code == SYN_REPORT:
            return st.copy()
        return None

    def reset(self, keys_down: set[int], values: dict[int, int]) -> report.State:
        """After lost events (SYN_DROPPED): the state read back from the device."""
        self.state = report.State()
        for code in keys_down:
            self.event(EV_KEY, code, 1)
        for code, v in values.items():
            self.event(EV_ABS, code, v)
        return self.state.copy()


def decoder_for(keys: set[int], absinfo: dict[int, tuple[int, int]], driver: str,
                taught: dict | None = None, product: int | None = None) -> Decoder:
    """How to read a gamepad, from what it has (`absinfo`: axis -> (min, max)) and its
    Linux driver; `taught`: what the layout check saved for it, if it was taught."""
    ranges = {c: Axis(lo, hi) for c, (lo, hi) in absinfo.items()}
    if taught:
        d = _from_taught(taught, ranges)
        if d is not None:
            return d
    buttons = {c: n for c, n in BUTTONS.items() if c in keys}
    if driver in LEGACY_XY:
        top, left = BTN_WEST, BTN_NORTH   # xpad: BTN_X (0x133) is X, BTN_Y (0x134) is Y
    else:
        top, left = BTN_NORTH, BTN_WEST   # by position
    if driver == "nintendo" and CAPTURE in keys:
        buttons[CAPTURE] = "SHARE"
    if top in keys:
        buttons[top] = "Y"
    if left in keys:
        buttons[left] = "X"
    sticks = {ABS_X: ("LX", 1), ABS_Y: ("LY", 1)}
    triggers: dict[int, str] = {}
    old_ps4 = driver == "sony" and product in OLD_SONY_PS4
    if old_ps4 or (ABS_RX not in absinfo and ABS_Z in absinfo and ABS_RZ in absinfo):
        sticks.update({ABS_Z: ("RX", 1), ABS_RZ: ("RY", 1)})
        triggers = {ABS_RX: "LT", ABS_RY: "RT"}
    else:
        sticks.update({ABS_RX: ("RX", 1), ABS_RY: ("RY", 1)})
        triggers = {ABS_Z: "LT", ABS_RZ: "RT"}
    sticks = {c: v for c, v in sticks.items() if c in absinfo}
    triggers = {c: v for c, v in triggers.items() if c in absinfo}
    for code, name in DIGITAL_TRIGGERS.items():  # only if there's no analogue one
        if code in keys and name not in triggers.values():
            buttons[code] = name
    return Decoder(sticks, triggers, buttons, ranges, hat=ABS_HAT0X in absinfo)


def taught_ok(saved: dict) -> bool:
    """Has the layout check taught everything Buff needs to drive another make's pad?"""
    d = _from_taught(saved, {})
    return d is not None and {"A", "B", "X", "Y"} <= set(d.buttons.values())


def _from_taught(saved: dict, ranges: dict[int, Axis]) -> Decoder | None:
    """A layout the person taught with the layout check (Linux's codes, by Buff's name)."""
    c = saved.get("controls")
    if not isinstance(c, dict):
        return None
    try:
        sticks = {}
        for axis in ("LX", "LY", "RX", "RY"):
            plus = c[axis + "+"]
            sticks[int(plus["code"])] = (axis, 1 if plus["sign"] > 0 else -1)
        triggers, buttons, flipped, hat_map = {}, {}, set(), {}
        for t in ("LT", "RT"):
            if c[t].get("type") == "key":
                buttons[int(c[t]["code"])] = t
            else:
                triggers[int(c[t]["code"])] = t
                if (c[t].get("sign") or 1) < 0:  # its value falls as it's pulled
                    flipped.add(int(c[t]["code"]))
        for name in ("A", "B", "X", "Y", "LB", "RB", "VIEW", "MENU", "HOME", "LS", "RS"):
            if name in c:
                buttons[int(c[name]["code"])] = name
        for d in ("DUP", "DDOWN", "DLEFT", "DRIGHT"):
            if d in c and c[d].get("type") in ("hat", "axis"):  # on an axis: where it was seen
                hat_map[(int(c[d]["code"]), 1 if c[d]["sign"] > 0 else -1)] = d
            elif d in c:
                buttons[int(c[d]["code"])] = d
        from buff.layout import LEARNED_EXTRAS
        extra = sorted((k for k in c if k.startswith("P") and k[1:].isdigit()), key=lambda k: int(k[1:]))
        for i, k in enumerate(extra[:len(LEARNED_EXTRAS)]):
            buttons[int(c[k]["code"])] = LEARNED_EXTRAS[i]
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    return Decoder(sticks, triggers, buttons, ranges, flipped=flipped, hat_map=hat_map)


# ---- what Linux says about it -----------------------------------------------------------

INPUT_ROOT = "/sys/class/input"  # (tests point these at a pretend /sys)
SYS_CLASS = "/sys/class"


def sys_device(node: str) -> str:
    """The device behind /dev/input/eventN in /sys."""
    return os.path.realpath(f"{INPUT_ROOT}/{os.path.basename(node)}/device")


# Pads programs make (Buff's own, Steam's) through uinput sit here. (Not everything under
# /devices/virtual is made up: Bluetooth controllers come through BlueZ's uhid, under
# /devices/virtual/misc/uhid, and are as real as any.)
MADE_BY_PROGRAMS = "/devices/virtual/input/"


def is_virtual(node: str) -> bool:
    """Made by a program (Buff's own pad, Steam's): never a controller to drive."""
    return MADE_BY_PROGRAMS in sys_device(node) + "/"


def driver_of(node: str) -> str:
    """The kernel driver behind it: 'xpad', 'playstation', 'sony', 'nintendo', 'hid-generic'…"""
    d = sys_device(node)
    for up in (d, os.path.dirname(d), os.path.dirname(os.path.dirname(d))):
        link = os.path.join(up, "driver")
        if os.path.islink(link):
            return os.path.basename(os.path.realpath(link))
    return ""


def usb_device(node: str) -> str | None:
    """The USB device the gamepad is on (None over Bluetooth)."""
    d = sys_device(node)
    while d and d != "/":
        if os.path.exists(os.path.join(d, "idVendor")):
            return d
        d = os.path.dirname(d)
    return None


def has_sound(node: str, root: str | None = None) -> bool:
    """A headset jack: a sound card on the same USB device (a PS4 pad on a cable has one)."""
    usb = usb_device(node)
    if not usb:
        return False
    for card in glob.glob(f"{root or SYS_CLASS}/sound/card*"):
        if os.path.realpath(f"{card}/device").startswith(usb + "/"):
            return True
    return False


def battery_supply(node: str) -> str | None:
    """The power_supply folder for its battery, if its driver reports one."""
    d = sys_device(node)
    for supply in glob.glob(f"{SYS_CLASS}/power_supply/*"):
        if not os.path.exists(f"{supply}/capacity"):
            continue
        owner = os.path.realpath(f"{supply}/device")
        if owner and owner != "/" and (d == owner or d.startswith(owner + "/")):
            return supply
    return None


def read_battery(supply: str) -> tuple[int | None, str]:
    """(percent, 'charging' / 'full' / 'discharging' / '')."""
    try:
        level = int(Path(supply, "capacity").read_text().strip())
    except (OSError, ValueError):
        level = None
    try:
        state = Path(supply, "status").read_text().strip().lower()
    except OSError:
        state = ""
    return level, state


def nice_name(name: str, vendor: int) -> str:
    """'Sony Interactive Entertainment Wireless Controller' -> 'PlayStation controller'."""
    low = name.lower()
    if vendor == 0x054C or "sony" in low or "dualsense" in low or "dualshock" in low:
        return "PlayStation controller" if "dualsense" not in low else "DualSense controller"
    if vendor == 0x045E or "xbox" in low or "x-box" in low:
        return "Xbox controller"
    if vendor == 0x057E or "nintendo" in low or "pro controller" in low:
        return "Switch Pro controller" if "pro" in low else "Nintendo controller"
    if vendor == 0x2DC8 or "8bitdo" in low:
        return "8BitDo controller"
    return name.strip() or "Gamepad"


# ---- finding them -------------------------------------------------------------------------

def _bitmap(path: str) -> set[int]:
    """A /sys capabilities bitmap ('1f0000 0 0 ...', most significant word first)."""
    try:
        words = Path(path).read_text().split()
    except (OSError, ValueError):
        return set()
    bits, word_bits = set(), 64 if os.uname().machine.endswith("64") else 32
    for i, w in enumerate(reversed(words)):
        try:
            v = int(w, 16)
        except ValueError:
            return set()
        n = 0
        while v:
            if v & 1:
                bits.add(i * word_bits + n)
            v >>= 1
            n += 1
    return bits


def _read(path: str) -> str:
    try:
        return Path(path).read_text(errors="replace").strip()
    except OSError:
        return ""


def find(root: str | None = None) -> list:
    """Every real gamepad other than a SCUF one (SCUF ones are read raw), as device.Match:
    decoder 'evdev' if the person chose to use it with Buff; None (how 'ask' or 'left')
    if not. Looked up in /sys, so nothing is opened."""
    from buff import device
    found = []
    root = root or INPUT_ROOT
    for ev in sorted(glob.glob(f"{root}/event*"), key=lambda p: int(p.rsplit("event", 1)[1] or 0)
                     if p.rsplit("event", 1)[1].isdigit() else 0):
        node = "/dev/input/" + os.path.basename(ev)
        dev = os.path.realpath(f"{ev}/device")
        if MADE_BY_PROGRAMS in dev + "/":
            continue
        keys, axes = _bitmap(f"{dev}/capabilities/key"), _bitmap(f"{dev}/capabilities/abs")
        if not is_gamepad(keys, axes):
            continue
        try:
            vendor, product = int(_read(f"{dev}/id/vendor"), 16), int(_read(f"{dev}/id/product"), 16)
            bus = int(_read(f"{dev}/id/bustype") or "0", 16)
        except ValueError:
            continue
        if vendor in device.VENDORS:
            continue  # a SCUF: the raw reader has it
        name = nice_name(_read(f"{dev}/name"), vendor)
        conn = "wireless" if bus == BUS_BLUETOOTH or "wireless" in _read(f"{dev}/name").lower() else "wired"
        pick = chosen(vendor, product)
        if pick:
            found.append(device.Match(node, vendor, product, name, conn, "evdev", "generic"))
        else:
            found.append(device.Match(node, vendor, product, name, conn, None,
                                      "ask" if pick is None else "left",
                                      "Buff can drive it: open Buff to choose"))
    return found


# ---- keeping games from reading a chosen pad directly -------------------------------------
# Buff grabs a chosen pad's input device, so games get nothing from it there. But Steam's
# rules (and InputPlumber's, and some distributions') let any program open PlayStation and
# Switch pads' raw channel (hidraw), and SDL, which most games use, prefers that channel:
# such a game would see every press twice, from the pad and from Buff's pad. Buff doesn't
# use that channel for other makes, so this rule takes it away from everyone at the screen,
# for the pads the person chose only. It sorts after the rules that grant it (Steam's 60-,
# Nobara's /etc 71-sony-controllers) and before 73-seat-late, which applies them.
PADS_RULE = "/etc/udev/rules.d/72-buff-pads.rules"
_IDS = re.compile(r"^([0-9a-f]{4}):([0-9a-f]{4})$")


def pads_rule_text(picks: dict[str, bool]) -> str:
    """The rule for the pads chosen to use with Buff ('' if none)."""
    lines = []
    for ids, use in sorted(picks.items()):
        m = _IDS.match(ids) if use else None
        if not m:
            continue
        v, p = m.groups()
        lines += [f'KERNEL=="hidraw*", ATTRS{{idVendor}}=="{v}", ATTRS{{idProduct}}=="{p}", TAG-="uaccess"',
                  f'KERNEL=="hidraw*", KERNELS=="*{v.upper()}:{p.upper()}*", TAG-="uaccess"']
        if v == "045e":  # xpadneo's Share button (see XPADNEO_SHARE): Buff may read it
            # (udev's ATTRS must all match ONE parent: the input device has all three)
            lines.append(f'SUBSYSTEM=="input", KERNEL=="event*", ATTRS{{id/vendor}}=="{v}", '
                         f'ATTRS{{id/product}}=="{p}", ATTRS{{name}}=="* Keyboard", TAG+="uaccess"')
    if not lines:
        return ""
    return ("# Made by Buff (Tools -> Other controllers): games read these pads only through\n"
            "# Buff's pad, and Buff may read an Xbox pad's Share button on Bluetooth.\n"
            "# Buff's uninstaller removes this file.\n" + "\n".join(lines) + "\n")


def pads_rule_ids(path: str = PADS_RULE) -> set[str]:
    """The pads the installed rule covers."""
    try:
        text = Path(path).read_text()
    except (OSError, ValueError):
        return set()
    return {f"{v}:{p}" for v, p in re.findall(
        r'ATTRS\{idVendor\}=="([0-9a-f]{4})", ATTRS\{idProduct\}=="([0-9a-f]{4})"', text)}


def pads_rule_current(picks: dict[str, bool], path: str = PADS_RULE) -> bool:
    """Whether the installed rule is the one these choices make (none, if none)."""
    try:
        have = Path(path).read_text()
    except (OSError, ValueError):
        have = ""
    return have == pads_rule_text(picks)


def pads_rule_command(text: str, staged: str) -> list[str]:
    """What the app runs through pkexec (which asks for the password): put the rule in
    place from `staged` (a file the app wrote), or remove it if `text` is empty, then have
    udev reread its rules. (A pad already plugged in keeps its access until it's plugged
    in again or switched off and on.)"""
    if text:
        job = f'install -m 644 "$1" {PADS_RULE}'
    else:
        job = f"rm -f {PADS_RULE}"
    return ["sh", "-c", job + " && udevadm control --reload", "sh", staged]


# ---- the touchpad and motion sensors beside some pads -------------------------------------
# Linux makes PlayStation pads three input devices, one parent in /sys: the gamepad, its
# touchpad and its motion sensors; a Switch Pro Controller two (the gamepad and its "IMU").
# The touchpad has one switch under it: where the finger is when it clicks says left,
# middle or right, as Steam does. The gyro gives turning speeds, in steps per degree a
# second that the driver states (the axes' resolution).
ABS_X, ABS_RX, ABS_RY, ABS_RZ = 0x00, 0x03, 0x04, 0x05
ABS_MT_POSITION_X = 0x35
BTN_LEFT = 0x110
PROP_BUTTONPAD, PROP_ACCELEROMETER = 2, 6
TOUCH_ZONES = ("TOUCH_L", "TOUCH_C", "TOUCH_R")
# xpadneo (an add-on driver for Xbox pads on Bluetooth) moves the Share button off the
# gamepad onto a "Keyboard" device of its own, as F12 (its BTN_SHARE). That device is
# a keyboard, so only the system may read it until the pads rule lets the person do so.
XPADNEO_SHARE = 88  # KEY_F12


_MAC = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")


def bluetooth_address(uniq: str | None, bus: int) -> str | None:
    """A Bluetooth pad's own address (Linux gives it as the input device's "uniq")."""
    mac = (uniq or "").strip().lower()
    return mac.upper() if bus == BUS_BLUETOOTH and _MAC.match(mac) else None


def switch_off_command(mac: str) -> list[str]:
    """Ending a Bluetooth pad's connection from the computer's side switches it off (seen
    with an Xbox Series pad: it went off and stayed off). BlueZ lets the person at the
    computer do this without a password."""
    return ["bluetoothctl", "disconnect", mac]


class ShareKey:
    """xpadneo's Share button, read from its Keyboard device."""

    def __init__(self) -> None:
        self.down = False

    def event(self, etype: int, code: int, value: int) -> bool:
        if etype == EV_KEY and code == XPADNEO_SHARE and bool(value) != self.down:
            self.down = bool(value)
            return True
        return False

    def pressed(self) -> set[str]:
        return {"SHARE"} if self.down else set()


def siblings(node: str, root: str | None = None) -> dict[str, str]:
    """The pad's touchpad and motion sensors, if it has them: {"touchpad": node,
    "motion": node}."""
    root = root or INPUT_ROOT
    me = os.path.realpath(f"{root}/{os.path.basename(node)}/device")
    parent = os.path.dirname(me)
    out: dict[str, str] = {}
    if MADE_BY_PROGRAMS in parent + "/":  # programs' devices all share one parent
        return out
    for ev in sorted(glob.glob(f"{root}/event*")):
        dev = os.path.realpath(f"{ev}/device")
        if dev == me or os.path.dirname(dev) != parent:
            continue
        props = _bitmap(f"{dev}/properties")
        keys, axes = _bitmap(f"{dev}/capabilities/key"), _bitmap(f"{dev}/capabilities/abs")
        there = "/dev/input/" + os.path.basename(ev)
        if PROP_ACCELEROMETER in props and {ABS_RX, ABS_RY} <= axes:
            out.setdefault("motion", there)
        elif BTN_LEFT in keys and axes & {ABS_X, ABS_MT_POSITION_X} and (
                PROP_BUTTONPAD in props or _read(f"{dev}/name").endswith("Touchpad")):
            out.setdefault("touchpad", there)
        elif XPADNEO_SHARE in keys and _read(f"{dev}/name").endswith(" Keyboard"):
            out.setdefault("keys", there)  # xpadneo's: an Xbox pad's Share button, on Bluetooth
    return out


class Touch:
    """A touchpad's click, as the zone the finger is in: TOUCH_L, TOUCH_C or TOUCH_R."""

    def __init__(self, x_code: int, lo: int, hi: int):
        self.x_code, self.lo, self.hi = x_code, lo, max(hi, lo + 1)
        self.x: int | None = None
        self.down: str | None = None

    def zone(self) -> str:
        if self.x is None:
            return "TOUCH_C"
        part = (self.x - self.lo) / (self.hi - self.lo)
        return TOUCH_ZONES[0 if part < 1 / 3 else 2 if part > 2 / 3 else 1]

    def event(self, etype: int, code: int, value: int) -> bool:
        """True when the pressed zone changed."""
        if etype == EV_ABS and code == self.x_code:
            self.x = value
        elif etype == EV_KEY and code == BTN_LEFT:
            was = self.down
            self.down = self.zone() if value else None  # (the zone stays while held)
            if value and was:
                self.down = was
            return self.down != was
        return False

    def pressed(self) -> set[str]:
        return {self.down} if self.down else set()


class Motion:
    """The gyro: how fast the controller turns right (yaw) and tilts up (pitch), in
    degrees a second, and how far it turned since last asked. Learns its resting reading
    whenever it lies still, so it doesn't drift."""
    DEADBAND = 0.6       # degrees a second: slower counts as still (sensor noise)
    REST_RATE = 2.0      # slower than this on every axis, for REST_TIME…
    REST_TIME = 1.5      # …seconds: lying still, so the average is its zero
    # Linux's axes for both drivers: x to the right, y up out of the buttons, z towards
    # you; a turn to the right is a negative turn about y. (To check on each make.)
    SIGNS = {"default": (-1, 1)}

    def __init__(self, res: dict[int, float], driver: str = ""):
        self.res = {c: (r if r and r > 0 else 1024.0) for c, r in res.items()}
        for c in (ABS_RX, ABS_RY, ABS_RZ):
            self.res.setdefault(c, 1024.0)
        self.yaw_sign, self.pitch_sign = self.SIGNS.get(driver, self.SIGNS["default"])
        self.raw = {ABS_RX: 0, ABS_RY: 0, ABS_RZ: 0}
        self.bias = {ABS_RX: 0.0, ABS_RY: 0.0, ABS_RZ: 0.0}
        self.last: float | None = None
        self.rest_since: float | None = None
        self.rest_sum = {c: 0.0 for c in self.raw}
        self.rest_n = 0
        self.rate = (0.0, 0.0)
        self.turned = [0.0, 0.0]

    def event(self, etype: int, code: int, value: int, now: float) -> bool:
        """True at the end of each report (new speeds)."""
        if etype == EV_ABS and code in self.raw:
            self.raw[code] = value
        elif etype == EV_SYN and code == SYN_REPORT:
            self._step(now)
            return True
        return False

    def _step(self, now: float) -> None:
        rates = {c: (self.raw[c] - self.bias[c]) / self.res[c] for c in self.raw}
        if all(abs(r) < self.REST_RATE for r in rates.values()):
            if self.rest_since is None:
                self.rest_since, self.rest_n = now, 0
                self.rest_sum = {c: 0.0 for c in self.raw}
            self.rest_n += 1
            for c in self.raw:
                self.rest_sum[c] += self.raw[c]
            if now - self.rest_since >= self.REST_TIME and self.rest_n >= 10:
                self.bias = {c: self.rest_sum[c] / self.rest_n for c in self.raw}
                self.rest_since = None
        else:
            self.rest_since = None

        def still(v: float) -> float:
            return 0.0 if abs(v) < self.DEADBAND else v

        yaw = still(self.yaw_sign * rates[ABS_RY])
        pitch = still(self.pitch_sign * rates[ABS_RX])
        dt = 0.0 if self.last is None else min(0.05, max(0.0, now - self.last))
        self.last = now
        self.rate = (yaw, pitch)
        self.turned[0] += yaw * dt
        self.turned[1] += pitch * dt

    def take_turn(self) -> tuple[float, float]:
        """Degrees turned right and up since last asked."""
        t = (self.turned[0], self.turned[1])
        self.turned = [0.0, 0.0]
        return t
