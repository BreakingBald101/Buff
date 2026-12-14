"""Which control is which: from a controller's own description to Buff's names.

The controller's HID description says where each control sits in its message
(see hiddesc). A layout says which described control is which button on the pad:
built in for the models Buff knows, or learned with the app's layout check for
anything else. Positions always come from the controller itself, so a firmware update
that moves things around keeps working.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from buff import hiddesc
from buff.hiddesc import GENERIC_DESKTOP as GD
from buff.report import HAT, State

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "buff"
LAYOUTS_DIR = CONFIG_DIR / "layouts"
VENDOR_PAGE = 0xFF00


@dataclass
class Layout:
    """Described control -> Buff's name. Usages are (page, usage) pairs."""
    sticks: dict[str, tuple[tuple[int, int], int]]  # "LX" -> (usage, +1 or -1)
    triggers: dict[str, tuple[int, int]]            # "LT" -> usage
    buttons: dict[int, str]                         # button number -> name
    hat: tuple[int, int] | None = (GD, hiddesc.HAT)
    hat_buttons: dict[int, str] = field(default_factory=dict)  # d-pad given as buttons
    extras: dict[int, str] = field(default_factory=dict)  # bit of the vendor field -> name
    # bit of the vendor field that's set while a headset is plugged into the controller
    headset_bit: int | None = None


ENVISION_PRO_V2 = Layout(
    sticks={"LX": ((GD, hiddesc.X), 1), "LY": ((GD, hiddesc.Y), 1),
            "RX": ((GD, hiddesc.Z), 1), "RY": ((GD, hiddesc.RZ), 1)},
    triggers={"LT": (GD, hiddesc.RX), "RT": (GD, hiddesc.RY)},
    buttons={1: "A", 2: "B", 3: "X", 4: "Y", 5: "LB", 6: "RB", 7: "VIEW", 8: "MENU",
             9: "LS", 10: "RS", 11: "HOME", 12: "G1", 13: "G2", 14: "G3", 15: "G4",
             16: "G5", 17: "PROFILE", 18: "B18", 19: "B19"},
    extras={0: "PADDLE_L1", 1: "PADDLE_L2", 2: "PADDLE_R1", 3: "PADDLE_R2",
            4: "SAX_L", 5: "SAX_R"},
    headset_bit=12,  # set while a headset is plugged in; found by plugging one in and out
)

# Linux's names for described controls (what the layout check records) -> the usages.
_ABS_USAGE = {0: hiddesc.X, 1: hiddesc.Y, 2: hiddesc.Z, 3: hiddesc.RX, 4: hiddesc.RY,
              5: hiddesc.RZ, 16: hiddesc.HAT, 17: hiddesc.HAT}
BTN_GAMEPAD, BTN_TRIGGER_HAPPY = 0x130, 0x2C0
# Extra buttons a learned layout found, in the order the layout check asked for them.
LEARNED_EXTRAS = ["PADDLE_L1", "PADDLE_L2", "PADDLE_R1", "PADDLE_R2", "SAX_L", "SAX_R",
                  "G1", "G2", "G3", "G4", "G5", "PROFILE"]


def _button_number(code: int) -> int | None:
    """Linux's button code -> the described button number (how Linux numbers them)."""
    if BTN_GAMEPAD <= code < BTN_GAMEPAD + 16:
        return code - BTN_GAMEPAD + 1
    if BTN_TRIGGER_HAPPY <= code < BTN_TRIGGER_HAPPY + 40:
        return code - BTN_TRIGGER_HAPPY + 17
    return None


def from_map(saved: dict) -> Layout | None:
    """A layout from what the app's layout check saved (Linux's names for things)."""
    c = saved.get("controls", {})
    try:
        sticks = {}
        for axis in ("LX", "LY", "RX", "RY"):
            plus = c[axis + "+"]
            # Buff's convention: right and down are positive, as on an Xbox pad.
            sticks[axis] = ((GD, _ABS_USAGE[plus["code"]]), 1 if plus["sign"] > 0 else -1)
        triggers = {t: (GD, _ABS_USAGE[c[t]["code"]]) for t in ("LT", "RT")}
        buttons: dict[int, str] = {}
        hat_buttons: dict[int, str] = {}
        for name in ("A", "B", "X", "Y", "LB", "RB", "VIEW", "MENU", "HOME", "LS", "RS"):
            n = _button_number(c[name]["code"])
            if n is None:
                return None
            buttons[n] = name
        hat = None
        for d in ("DUP", "DDOWN", "DLEFT", "DRIGHT"):
            if c[d]["type"] == "hat":
                hat = (GD, hiddesc.HAT)
            else:
                n = _button_number(c[d]["code"])
                if n is not None:
                    hat_buttons[n] = d
        extras_found = [k for k in c if k.startswith("P") and k[1:].isdigit()]
        for i, k in enumerate(sorted(extras_found, key=lambda k: int(k[1:]))):
            n = _button_number(c[k]["code"])
            if n is not None and i < len(LEARNED_EXTRAS):
                buttons[n] = LEARNED_EXTRAS[i]
    except (KeyError, TypeError, ValueError):
        return None
    return Layout(sticks, triggers, buttons, hat, hat_buttons)


def learned_path(vendor: int, product: int) -> Path:
    return LAYOUTS_DIR / f"{vendor:04x}-{product:04x}.json"


def learned(vendor: int, product: int) -> Layout | None:
    from buff.files import read_json
    data = read_json(learned_path(vendor, product))
    if not data:
        return None
    try:
        return from_map(data)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        return None  # damaged: as if never learned


class Decoder:
    """Turns one controller's messages into a State, using its description and a layout.
    Returns None for messages that aren't its gamepad report."""

    def __init__(self, report: hiddesc.Report, layout: Layout):
        self.report_id = report.report_id
        self.length = 1 + (report.bits + 7) // 8 if report.report_id else (report.bits + 7) // 8
        self.sticks = []
        for name, (usage, sign) in layout.sticks.items():
            f = report.find(*usage)
            if f is None:
                raise ValueError(f"the description has no {name}")
            self.sticks.append((name, f, sign))
        self.triggers = []
        for name, usage in layout.triggers.items():
            f = report.find(*usage)
            if f is None:
                raise ValueError(f"the description has no {name}")
            self.triggers.append((name, f))
        described = report.buttons()
        self.buttons = [(described[n], name) for n, name in layout.buttons.items()
                        if n in described]
        self.hat_buttons = [(described[n], name) for n, name in layout.hat_buttons.items()
                            if n in described]
        self.hat = report.find(*layout.hat) if layout.hat else None
        vendor = next((f for f in report.fields if f.page == VENDOR_PAGE), None)
        self.extras = ([(vendor.offset + bit, name) for bit, name in layout.extras.items()
                        if bit < vendor.size] if vendor else [])
        hb = layout.headset_bit
        self.headset_bit = vendor.offset + hb if vendor and hb is not None and hb < vendor.size else None

    def headset_in(self, data: bytes) -> bool | None:
        """Whether a headset is plugged into the controller; None if this controller
        doesn't say, or this isn't its gamepad message."""
        if self.headset_bit is None:
            return None
        if self.report_id:
            if not data or data[0] != self.report_id or len(data) < self.length:
                return None
            body = int.from_bytes(data[1:], "little")
        else:
            body = int.from_bytes(data, "little")
        return bool(body >> self.headset_bit & 1)

    def parse(self, data: bytes) -> State | None:
        if self.report_id:
            if not data or data[0] != self.report_id or len(data) < self.length:
                return None
            body = int.from_bytes(data[1:], "little")
        else:
            body = int.from_bytes(data, "little")
        st = State()
        for name, f, sign in self.sticks:
            v = f.read(body)
            if f.size != 16 or not f.signed:  # rescale anything else to -32768..32767
                lo, hi = (f.lmin, f.lmax) if f.lmax > f.lmin else (0, (1 << f.size) - 1)
                v = round((v - (lo + hi) / 2) / ((hi - lo) / 2) * 32767)
            v = max(-32768, min(32767, v if sign > 0 else -v))
            setattr(st, name.lower(), v)
        for name, f in self.triggers:
            v = f.read(body)
            lo, hi = (f.lmin, f.lmax) if f.lmax > f.lmin else (0, (1 << f.size) - 1)
            setattr(st, name.lower(), max(0, min(1023, round((v - lo) / (hi - lo) * 1023))))
        if self.hat:
            st.pressed |= HAT.get(self.hat.read(body) - self.hat.lmin, set())
        for f, name in self.buttons:
            if body >> f.offset & 1:
                st.pressed.add(name)
        for f, name in self.hat_buttons:
            if body >> f.offset & 1:
                st.pressed.add(name)
        for bit, name in self.extras:
            if body >> bit & 1:
                st.pressed.add(name)
        return st
