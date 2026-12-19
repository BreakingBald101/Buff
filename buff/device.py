"""Finding SCUF controllers among the system's devices, and knowing which is which."""

from __future__ import annotations

import glob
import os
from dataclasses import dataclass

from buff import ecodes as E
from buff import hiddesc, layout
from buff import linuxinput as evdev  # the few evdev calls Buff needs, in plain Python

CORSAIR, SCUF = 0x1B1C, 0x2E95  # SCUF's newer controllers carry Corsair's vendor id
VENDORS = {CORSAIR, SCUF}


@dataclass(frozen=True)
class Model:
    name: str
    connection: str
    layout: layout.Layout | None  # None: not confirmed yet, so it must be learned first


# (vendor, product) -> model. The V2 receiver reports 3a09 with the controller off and
# 3a08 once it connects; on a cable the controller itself is 3a05. With the switch on
# wireless, a cable only charges it: it shows as 3a06, with no gamepad.
MODELS = {
    (CORSAIR, 0x3A08): Model("SCUF Envision Pro V2", "wireless", layout.ENVISION_PRO_V2),
    (CORSAIR, 0x3A05): Model("SCUF Envision Pro V2", "wired", layout.ENVISION_PRO_V2),
    # The first Envision Pro: same commands as V2 (as OpenLinkHub drives them), but its
    # gamepad message hasn't been checked on real hardware, so its layout is learned.
    (SCUF, 0x434E): Model("SCUF Envision Pro", "wireless", None),
    (SCUF, 0x434D): Model("SCUF Envision Pro", "wired", None),
}
IGNORED = {(CORSAIR, 0x3A09), (CORSAIR, 0x3A06)}


@dataclass
class Match:
    """What Buff makes of one controller."""
    node: str
    vendor: int
    product: int
    name: str
    connection: str
    decoder: layout.Decoder | None  # None: Buff leaves this controller alone
    how: str  # "known", "learned", "unknown" (model) or "changed" (firmware)
    reason: str = ""


def _ids(h: str) -> tuple[int, int] | None:
    try:
        with open(os.path.join(h, "device", "uevent"), errors="replace") as f:
            for line in f:
                if line.startswith("HID_ID="):
                    _bus, vid, pid = line.strip().split("=", 1)[1].split(":")
                    return int(vid, 16), int(pid, 16)
    except (OSError, ValueError):
        pass
    return None


def _name(h: str) -> str:
    try:  # (a name with odd bytes, from a firmware glitch, shows them as �)
        with open(os.path.join(h, "device", "uevent"), errors="replace") as f:
            for line in f:
                if line.startswith("HID_NAME="):
                    return line.strip().split("=", 1)[1] or "SCUF controller"
    except OSError:
        pass
    return "SCUF controller"


def classify(node: str) -> Match | None:
    """What this hidraw node is, if it's a SCUF gamepad; None if it isn't one."""
    h = f"/sys/class/hidraw/{os.path.basename(node)}"
    ids = _ids(h)
    if ids is None or ids[0] not in VENDORS or ids in IGNORED:
        return None
    try:
        with open(os.path.join(h, "device", "report_descriptor"), "rb") as f:
            desc = f.read()
    except OSError:
        return None
    return identify(node, ids[0], ids[1], _name(h), desc)


def identify(node: str, vid: int, pid: int, hw_name: str, desc: bytes) -> Match | None:
    """What a SCUF device is, from its ids, name and HID description."""
    if vid not in VENDORS or (vid, pid) in IGNORED:
        return None
    rep = hiddesc.gamepad_report(desc)
    if rep is None:
        return None
    ids = (vid, pid)
    model = MODELS.get(ids)
    name = model.name if model else hw_name
    conn = model.connection if model else (
        "wireless" if any(w in hw_name.lower() for w in ("receiver", "dongle", "wireless"))
        else "wired")
    why = ""
    if model and model.layout:
        try:
            return Match(node, vid, pid, name, conn, layout.Decoder(rep, model.layout), "known")
        except ValueError as e:
            why = f"its firmware describes its controls differently ({e})"
    taught = layout.learned(vid, pid)
    if taught:
        try:
            return Match(node, vid, pid, name, conn, layout.Decoder(rep, taught), "learned")
        except ValueError as e:
            why = f"the learned layout doesn't fit ({e})"
    if why:
        return Match(node, vid, pid, name, conn, None, "changed", why)
    return Match(node, vid, pid, name, conn, None, "unknown",
                 "Buff hasn't been taught this controller's layout yet")


def controllers() -> list[Match]:
    """Every SCUF gamepad that's on, usable by Buff or not, in a stable order."""
    found = []
    for h in sorted(glob.glob("/sys/class/hidraw/hidraw*"),
                    key=lambda h: int(h.rsplit("hidraw", 1)[1] or 0)):
        m = classify("/dev/" + os.path.basename(h))
        if m:
            found.append(m)
    return found


def decoder_for(node: str) -> layout.Decoder | None:
    m = classify(node)
    return m.decoder if m else None


def is_scuf_gamepad(dev: evdev.InputDevice) -> bool:
    if dev.info.vendor not in VENDORS or (dev.info.vendor, dev.info.product) in IGNORED:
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
    usb = _usb_parent(hidraw_node) + "/" if hidraw_node else None
    near = []
    for path in evdev.list_devices():
        if want and _hid_of_event(path) != want:
            # A kernel that attaches the gamepad differently: accept one on the same USB
            # device, but only if nothing matches exactly.
            if usb and os.path.realpath(
                    f"/sys/class/input/{os.path.basename(path)}/device").startswith(usb):
                near.append(path)
            continue
        try:
            dev = evdev.InputDevice(path)
        except OSError:
            continue
        if is_scuf_gamepad(dev):
            return dev
        dev.close()
    for path in near:
        try:
            dev = evdev.InputDevice(path)
        except OSError:
            continue
        if is_scuf_gamepad(dev):
            return dev
        dev.close()
    return None


def private_gamepad(root: str = "/sys/class/input") -> bool:
    """True when the controller's own gamepad exists but nobody at the screen may open
    it: Buff's rule 71-buff-hide.rules keeps it away from Steam and games. Buff then
    has nothing to hide, and the layout check has nothing to read."""
    for n in glob.glob(f"{root}/event*"):
        try:
            with open(f"{n}/device/id/vendor", errors="replace") as f:
                vendor = f.read().strip().lower()
            with open(f"{n}/device/id/product", errors="replace") as f:
                product = f.read().strip().lower()
        except OSError:
            continue
        if vendor != "1b1c" or product not in ("3a05", "3a08", "3a09"):
            continue
        if not glob.glob(f"{n}/device/js*"):
            continue  # not the gamepad part of the receiver
        if not os.access(f"/dev/input/{os.path.basename(n)}", os.R_OK):
            return True
    return False


def axis_ranges(dev: evdev.InputDevice) -> dict[int, tuple[int, int]]:
    return {code: (info.min, info.max) for code, info in dev.capabilities().get(E.EV_ABS, [])}


GAMEPAD_USAGE = bytes([0x05, 0x01, 0x09, 0x05])  # Usage Page (Generic Desktop), Usage (Game Pad)


def gamepad_hidraw() -> str | None:
    """The /dev/hidraw node carrying a controller's full gamepad message, if one is on."""
    nodes = gamepad_hidraws()
    return nodes[0] if nodes else None


def node_of(player: dict | None) -> str | None:
    """The node of one player's controller (its entry in the driver's status note), if it's
    still there. No entry, or one that doesn't say: the first controller's."""
    node = (player or {}).get("node")
    if node is None:
        return gamepad_hidraw()
    return node if node in gamepad_hidraws() else None


def gamepad_hidraws() -> list[str]:
    """Every controller Buff can drive (one per receiver or cable)."""
    return [m.node for m in controllers() if m.decoder]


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
    m = classify(gamepad_node)
    return m.connection if m else "wireless"


HIDE_RULE = "71-buff-hide.rules"
RULE_DIRS = ("/etc/udev/rules.d", "/usr/lib/udev/rules.d", "/lib/udev/rules.d")


def hide_rule_installed(dirs: tuple[str, ...] = RULE_DIRS) -> bool:
    """Whether Buff's rule keeps the controller's own gamepad from everyone at the screen.
    Then, with the driver stopped, games see no controller at all (not the kernel's)."""
    return any(os.path.exists(os.path.join(d, HIDE_RULE)) for d in dirs)


def stopped_effect(hidden: bool | None = None) -> str:
    """What games get while the driver is stopped, in a few words."""
    if hidden is None:
        hidden = hide_rule_installed()
    return ("games don't see the controller at all until the driver starts again" if hidden
            else "games see the controller as Linux does (sticks and triggers mixed up)")

