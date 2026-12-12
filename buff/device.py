"""Finding the SCUF receiver's gamepad among the system's input devices."""

from __future__ import annotations

import glob
import os

import evdev
from evdev import ecodes as E

VENDOR = 0x1B1C
# The receiver reports 3a09 with the controller off and 3a08 once it connects.
PRODUCTS = {0x3A08, 0x3A09}


def is_scuf_gamepad(dev: evdev.InputDevice) -> bool:
    if dev.info.vendor != VENDOR or dev.info.product not in PRODUCTS:
        return False
    caps = dev.capabilities()
    return E.EV_ABS in caps and E.BTN_SOUTH in caps.get(E.EV_KEY, [])


def find_gamepad() -> evdev.InputDevice | None:
    """The receiver's gamepad interface, or None while the controller is off."""
    for path in evdev.list_devices():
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
    """The /dev/hidraw node carrying the receiver's full gamepad message, if connected."""
    for h in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        try:
            with open(os.path.join(h, "device", "uevent")) as f:
                uevent = f.read().upper()
            with open(os.path.join(h, "device", "report_descriptor"), "rb") as f:
                desc = f.read()
        except OSError:
            continue
        if "1B1C:00003A08" in uevent and GAMEPAD_USAGE in desc:
            return "/dev/" + os.path.basename(h)
    return None
