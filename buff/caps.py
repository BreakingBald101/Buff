"""What a controller can do, so the app, tray and Quick Menu only offer what works with it.

The driver works it out when a controller connects (`of_session`) and puts it in the
status note; the others read it back (`combined`). With no controller connected the app
uses the last one it saw, and with none ever seen it offers everything."""

from __future__ import annotations

import glob
import os
from pathlib import Path

# Things a controller may or may not let Buff do, and why not, in the app's words.
FEATURES = {
    "lights": "Buff can't set this controller's lights.",
    "sleep": "Buff can't change when this controller switches itself off.",
    "eco": "This controller has no eco mode Buff can change.",
    "battery": "This controller doesn't tell Buff its battery level.",
    "rumble": "Buff can't make this controller rumble.",
    "headset": "This controller has no headset jack of its own.",
    "gyro": "This controller has no motion sensors.",
    "own_jobs": "",  # G2–G4 work the headset by themselves (the Envision Pro V2)
}
D_PAD = ["DUP", "DDOWN", "DLEFT", "DRIGHT"]
LAST = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "buff" / "last-controller.json"


def has_sound(hidraw: str, root: str = "/sys/class") -> bool:
    """Whether the controller (or its receiver) is also a sound card: its headset jack."""
    from buff import device
    parent = device._usb_parent(hidraw)
    if not parent or parent == "/":
        return False
    for card in glob.glob(f"{root}/sound/card*"):
        if os.path.dirname(os.path.realpath(f"{card}/device")) == parent:
            return True
    return False


def buttons_of(decoder) -> list[str]:
    """Every button Buff's names give this controller (main and extra)."""
    if hasattr(decoder, "names"):  # another make's pad (generic.Decoder) says itself
        return decoder.names()
    names = {name for _f, name in decoder.buttons}
    names |= {name for _f, name in decoder.hat_buttons}
    names |= {name for _bit, name in decoder.extras}
    if decoder.hat is not None:
        names |= set(D_PAD)
    return sorted(names)


FAMILIES = {0x1B1C: "scuf", 0x2E95: "scuf", 0x045E: "xbox", 0x054C: "playstation",
            0x057E: "nintendo"}


def family_of(match) -> str:
    """Whose button names to show: 'scuf', 'xbox', 'playstation', 'nintendo' or 'other'."""
    return FAMILIES.get(getattr(match, "vendor", None), "other")


def of_session(decoder, commands=None, motors=None, match=None, sound: bool = False) -> dict:
    """What one connected controller can do, from what its session opened."""
    features = set()
    if commands is not None:  # the settings channel (Corsair's): lights, sleep, eco, battery
        features |= {"lights", "sleep", "eco", "battery"}
    if motors is not None:
        features.add("rumble")
    if sound:
        features.add("headset")
    if match is not None and (match.vendor, match.product) in OWN_JOBS_MODELS:
        features.add("own_jobs")
    return {"buttons": buttons_of(decoder), "features": sorted(features),
            "family": family_of(match) if match is not None else "scuf"}


OWN_JOBS_MODELS = {(0x1B1C, 0x3A08), (0x1B1C, 0x3A05)}


def combined(note: dict) -> dict | None:
    """Everything any connected controller can do; None if no controller says (none
    connected, or a driver from before this was added)."""
    known = [c["can"] for c in note.get("controllers") or []
             if isinstance(c, dict) and isinstance(c.get("can"), dict)]
    if not known:
        return None
    out = {"buttons": sorted({b for k in known for b in k.get("buttons") or [] if isinstance(b, str)}),
           "features": sorted({f for k in known for f in k.get("features") or [] if isinstance(f, str)})}
    family = next((k["family"] for k in known if isinstance(k.get("family"), str)), None)
    if family:  # (the first controller's names, if two makes are on together)
        out["family"] = family
    return out


def remember(caps: dict, path: Path = LAST) -> None:
    import json
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(caps))
        os.replace(tmp, path)
    except OSError:
        pass


SEEN = LAST.with_name("seen-controllers.json")


def seen(path: Path | None = None) -> dict[str, dict]:
    """Every controller seen so far: ids -> {"name", "can"} (the Test tab lists the ones
    that are off too, greyed)."""
    from buff.files import read_json
    raw = read_json(path or SEEN)
    return {k: v for k, v in raw.items() if isinstance(k, str) and isinstance(v, dict)
            and isinstance(v.get("name"), str)}


def note_seen(controllers: list, path: Path | None = None) -> None:
    """Remember the controllers on now (written only when something's new)."""
    import json
    path = path or SEEN
    known = seen(path)
    now = dict(known)
    for c in controllers:
        if isinstance(c, dict) and isinstance(c.get("ids"), str) and c.get("connection"):
            entry = {"name": str(c.get("name") or "Controller")}
            if isinstance(c.get("can"), dict):
                entry["can"] = c["can"]
            now[c["ids"]] = entry
    if now == known:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(now, indent=1))
        os.replace(tmp, path)
    except OSError:
        pass


def forget_seen(ids: str, path: Path | None = None) -> None:
    import json
    path = path or SEEN
    known = seen(path)
    if known.pop(ids, None) is None:
        return
    try:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(known, indent=1))
        os.replace(tmp, path)
    except OSError:
        pass


def last(path: Path = LAST) -> dict | None:
    """The controller seen last, so the app looks right while it's switched off."""
    from buff.files import read_json
    saved = read_json(path)
    if isinstance(saved.get("buttons"), list) and isinstance(saved.get("features"), list):
        return saved
    return None


def current(note: dict) -> dict | None:
    """What to adapt the app to: the connected controllers, else the last one seen,
    else None (offer everything)."""
    now = combined(note)
    if now is not None:
        if now != last():
            remember(now)
        return now
    return last()


def can(caps: dict | None, feature: str) -> bool:
    """Whether the controller can do this ('' or None: needs nothing, so yes)."""
    return not feature or caps is None or feature in caps.get("features", [])


def has(caps: dict | None, button: str) -> bool:
    return caps is None or button in caps.get("buttons", [])


def why_not(caps: dict | None, *features: str) -> str:
    """'' if every feature is there; otherwise the reason for the first that isn't."""
    for f in features:
        if not can(caps, f):
            return FEATURES.get(f) or "This controller can't do this."
    return ""
