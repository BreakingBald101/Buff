"""Finding the SCUF receiver's gamepad among the system's input devices."""

from __future__ import annotations

import glob
import os

from buff import ecodes as E
from buff import linuxinput as evdev  # the few evdev calls Buff needs, in plain Python

VENDOR = 0x1B1C
# The receiver reports 3a09 with the controller off and 3a08 once it connects;
# plugged in with a cable, the controller itself is 3a05. With the switch on wireless, a
# cable only charges it: it shows as 3a06, with no gamepad, and Buff leaves it alone.
PRODUCTS = {0x3A05, 0x3A08, 0x3A09}
CONNECTED = ("1B1C:00003A08", "1B1C:00003A05")  # HID_ID fragments with a live controller


def is_scuf_gamepad(dev: evdev.InputDevice) -> bool:
    if dev.info.vendor != VENDOR or dev.info.product not in PRODUCTS:
        return False
    caps = dev.capabilities()
    return E.EV_ABS in caps and E.BTN_SOUTH in caps.get(E.EV_KEY, [])


def _hid_of_event(path: str) -> str:
    """The HID device an /dev/input/eventN node belongs to (eventN -> inputM -> HID)."""
    return os.path.realpath(f"/sys/class/input/{os.path.basename(path)}/device/device")


def find_gamepad(hidraw_node: str | None = None) -> evdev.InputDevice | None:
    """The kernel's own gamepad for the controller, or None while it's off. Given the
    hidraw node Buff reads, only the gamepad on that same device counts, so a receiver
    and a cabled controller plugged in together can't get mixed up."""
    want = (os.path.realpath(f"/sys/class/hidraw/{os.path.basename(hidraw_node)}/device")
            if hidraw_node else None)
    for path in evdev.list_devices():
        if want and _hid_of_event(path) != want:
            continue
        try:
            dev = evdev.InputDevice(path)
        except OSError:
            continue
        if is_scuf_gamepad(dev):
            return dev
        dev.close()
    return None


def axis_ranges(dev: evdev.InputDevice) -> dict[int, tuple[int, int]]:
    return {code: (info.min, info.max) for code, info in dev.capabilities().get(E.EV_ABS, [])}


GAMEPAD_USAGE = bytes([0x05, 0x01, 0x09, 0x05])  # Usage Page (Generic Desktop), Usage (Game Pad)


def gamepad_hidraw() -> str | None:
    """The /dev/hidraw node carrying a controller's full gamepad message, if one is on."""
    nodes = gamepad_hidraws()
    return nodes[0] if nodes else None


def gamepad_hidraws() -> list[str]:
    """Every connected controller's gamepad node (one per receiver or cable)."""
    found = []
    for h in sorted(glob.glob("/sys/class/hidraw/hidraw*"),
                    key=lambda h: int(h.rsplit("hidraw", 1)[1] or 0)):
        try:
            with open(os.path.join(h, "device", "uevent")) as f:
                uevent = f.read().upper()
            with open(os.path.join(h, "device", "report_descriptor"), "rb") as f:
                desc = f.read()
        except OSError:
            continue
        if any(c in uevent for c in CONNECTED) and GAMEPAD_USAGE in desc:
            found.append("/dev/" + os.path.basename(h))
    return found


CORSAIR_PAGE = bytes([0x06, 0x42, 0xFF])  # Usage Page 0xff42: the command channel


def _usb_parent(node: str) -> str:
    """The USB device (not interface) a hidraw node belongs to."""
    path = os.path.realpath(f"/sys/class/hidraw/{os.path.basename(node)}/device")
    return os.path.dirname(os.path.dirname(path))  # .../5-4.4.1:1.3/0003:... -> .../5-4.4.1


def command_hidraw(gamepad_node: str) -> str | None:
    """The command-channel node on the same USB device as the gamepad node."""
    parent = _usb_parent(gamepad_node)
    for h in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        node = "/dev/" + os.path.basename(h)
        if node == gamepad_node or _usb_parent(node) != parent:
            continue
        try:
            with open(os.path.join(h, "device", "report_descriptor"), "rb") as f:
                if CORSAIR_PAGE in f.read():
                    return node
        except OSError:
            continue
    return None


def connection(gamepad_node: str) -> str:
    """'wired' (controller on a cable) or 'wireless' (through the receiver)."""
    try:
        with open(f"/sys/class/hidraw/{os.path.basename(gamepad_node)}/device/uevent") as f:
            return "wired" if "1B1C:00003A05" in f.read().upper() else "wireless"
    except OSError:
        return "wireless"
