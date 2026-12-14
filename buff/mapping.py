"""The mapping steps, telling a deliberate press from noise, and the saved map.

Pure logic: no Qt, no device. The setup app feeds raw events in, and the
driver later reads the saved map back out.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

EV_KEY, EV_ABS = 1, 3
ABS_HAT0X, ABS_HAT0Y = 16, 17
HATS = (ABS_HAT0X, ABS_HAT0Y)

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "buff"
MAP_PATH = CONFIG_DIR / "map.json"

# How far an axis must travel, as a share of its reach from rest (one direction), to count.
PRESS_SHARE = 0.6
# How close to rest everything must be to count as "let go".
REST_SHARE = 0.2


@dataclass(frozen=True)
class Step:
    id: str
    prompt: str
    kind: str  # "button" (key or d-pad hat), "trigger" (axis), "stick" (axis + direction)
    control: str  # which part of the picture to light up
    arrow: str = ""  # for stick steps: left, right, up, down


STEPS: list[Step] = [
    Step("A", "Press A", "button", "A"),
    Step("B", "Press B", "button", "B"),
    Step("X", "Press X", "button", "X"),
    Step("Y", "Press Y", "button", "Y"),
    Step("LB", "Press the left bumper", "button", "LB"),
    Step("RB", "Press the right bumper", "button", "RB"),
    Step("LT", "Pull the left trigger all the way", "trigger", "LT"),
    Step("RT", "Pull the right trigger all the way", "trigger", "RT"),
    Step("VIEW", "Press View (the small button left of centre)", "button", "VIEW"),
    Step("MENU", "Press Menu (the small button right of centre)", "button", "MENU"),
    Step("HOME", "Press the SCUF button", "button", "HOME"),
    Step("LS", "Click the left stick in", "button", "LS"),
    Step("RS", "Click the right stick in", "button", "RS"),
    Step("DUP", "Press up on the d-pad", "button", "DUP"),
    Step("DDOWN", "Press down on the d-pad", "button", "DDOWN"),
    Step("DLEFT", "Press left on the d-pad", "button", "DLEFT"),
    Step("DRIGHT", "Press right on the d-pad", "button", "DRIGHT"),
    Step("LX-", "Push the left stick all the way left", "stick", "LS", "left"),
    Step("LX+", "Push the left stick all the way right", "stick", "LS", "right"),
    Step("LY-", "Push the left stick all the way up", "stick", "LS", "up"),
    Step("LY+", "Push the left stick all the way down", "stick", "LS", "down"),
    Step("RX-", "Push the right stick all the way left", "stick", "RS", "left"),
    Step("RX+", "Push the right stick all the way right", "stick", "RS", "right"),
    Step("RY-", "Push the right stick all the way up", "stick", "RS", "up"),
    Step("RY+", "Push the right stick all the way down", "stick", "RS", "down"),
]

ACCEPTS = {"button": ("key", "hat"), "trigger": ("axis",), "stick": ("axis",)}
DIGITAL_TRIGGERS = {0x138, 0x139}  # BTN_TL2 / BTN_TR2: triggers that are only on or off (Switch)


def hit_key(hit: tuple) -> str:
    """A stable text form of a hit, for spotting the same input twice."""
    return ":".join(str(x) for x in hit)


class InputState:
    """Tracks the controller's raw state and reports each deliberate new input.

    A hit is ("key", code), ("hat", axis, sign) or ("axis", code, sign).
    """

    def __init__(self, ranges: dict[int, tuple[int, int]]):
        self.ranges = {c: r for c, r in ranges.items() if c not in HATS}
        self.rest = {c: (0 if lo < 0 else lo) for c, (lo, _hi) in self.ranges.items()}
        self.span = {c: hi - lo for c, (lo, hi) in self.ranges.items()}
        self.values: dict[int, int] = dict(self.rest)
        self.hats = {h: 0 for h in HATS}
        self.keys: set[int] = set()

    def feed(self, etype: int, code: int, value: int) -> tuple | None:
        if etype == EV_KEY:
            if value == 1:
                self.keys.add(code)
                return ("key", code)
            if value == 0:
                self.keys.discard(code)
            return None
        if etype != EV_ABS:
            return None
        if code in HATS:
            was, self.hats[code] = self.hats[code], value
            return ("hat", code, value) if value and value != was else None
        if code not in self.span:
            return None
        before = self._pushed(code)
        self.values[code] = value
        if self._pushed(code) and not before:
            return ("axis", code, 1 if value > self.rest[code] else -1)
        return None

    def _pushed(self, code: int) -> bool:
        return abs(self.share(code)) > PRESS_SHARE

    def released(self) -> bool:
        if self.keys or any(self.hats.values()):
            return False
        return all(abs(self.share(c)) < REST_SHARE for c in self.span)

    def share(self, code: int) -> float:
        """How far an axis is from rest, from -1 to 1 (0 to 1 for a trigger)."""
        if code not in self.span:
            return 0.0
        lo, hi = self.ranges[code]
        if self.rest[code] == lo:  # one-sided, like a trigger
            return (self.values[code] - lo) / max(hi - lo, 1)
        half = max(hi, -lo) or 1
        return max(-1.0, min(1.0, (self.values[code] - self.rest[code]) / half))


class Session:
    """One run through the steps, then the extra buttons."""

    def __init__(self) -> None:
        self.index = 0
        self.found: dict[str, tuple | None] = {}
        self.extras: list[tuple] = []
        self.in_extras = False

    @property
    def step(self) -> Step | None:
        return None if self.in_extras or self.index >= len(STEPS) else STEPS[self.index]

    def owner_of(self, hit: tuple) -> str | None:
        key = hit_key(hit)
        for sid, h in self.found.items():
            if h is not None and hit_key(h) == key:
                return sid
        for n, h in enumerate(self.extras, 1):
            if hit_key(h) == key:
                return f"P{n}"
        return None

    def offer(self, hit: tuple) -> tuple[str, str]:
        """Try a hit against the current step: ('ok'|'taken'|'wrong'|'ignored', detail)."""
        owner = self.owner_of(hit)
        if self.in_extras:
            if hit[0] not in ("key", "hat"):
                return "ignored", ""
            if owner:
                return "taken", owner
            self.extras.append(hit)
            return "ok", f"P{len(self.extras)}"
        step = self.step
        if step is None:
            return "ignored", ""
        digital_trigger = step.kind == "trigger" and hit[0] == "key" and hit[1] in DIGITAL_TRIGGERS
        if hit[0] not in ACCEPTS[step.kind] and not digital_trigger:
            return "wrong", step.kind
        if owner:
            return "taken", owner
        self.found[step.id] = hit
        self.index += 1
        if self.index >= len(STEPS):
            self.in_extras = True
        return "ok", step.id

    def skip(self) -> None:
        if self.in_extras:
            return
        if self.step:
            self.found[self.step.id] = None
            self.index += 1
        if self.index >= len(STEPS):
            self.in_extras = True

    def back(self) -> None:
        if self.in_extras and self.extras:
            self.extras.pop()
            return
        self.in_extras = False
        if self.index > 0:
            self.index -= 1
            self.found.pop(STEPS[self.index].id, None)


def to_map(session: Session, device: dict, ranges: dict[int, tuple[int, int]]) -> dict:
    controls: dict[str, dict] = {}
    for sid, hit in session.found.items():
        if hit is not None:
            controls[sid] = _entry(hit, ranges)
    for n, hit in enumerate(session.extras, 1):
        controls[f"P{n}"] = _entry(hit, ranges)
    return {"version": 1, "device": device, "controls": controls}


def _entry(hit: tuple, ranges: dict[int, tuple[int, int]]) -> dict:
    kind, code = hit[0], hit[1]
    entry: dict = {"type": kind, "code": code}
    if kind in ("hat", "axis"):
        entry["sign"] = hit[2]
    if kind == "axis":
        entry["min"], entry["max"] = ranges[code]
    return entry


def save(data: dict, path: Path = MAP_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(path)
    return path


def load(path: Path = MAP_PATH) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


class Reader:
    """Turns raw events into control states using a saved map (for the live test)."""

    def __init__(self, data: dict):
        self.keys: dict[int, str] = {}
        self.hats: dict[tuple[int, int], str] = {}
        self.triggers: dict[int, str] = {}
        self.sticks: dict[int, tuple[str, int]] = {}  # axis code -> ("LX", sign)
        for cid, e in data.get("controls", {}).items():
            if e["type"] == "key":
                self.keys[e["code"]] = cid
            elif e["type"] == "hat":
                self.hats[(e["code"], e["sign"])] = cid
            elif cid in ("LT", "RT"):
                self.triggers[e["code"]] = cid
            elif cid.endswith("+") and cid[:2] in ("LX", "LY", "RX", "RY"):
                self.sticks[e["code"]] = (cid[:2], e["sign"])

    def pressed(self, state: InputState) -> set[str]:
        out = {self.keys[k] for k in state.keys if k in self.keys}
        for (axis, sign), cid in self.hats.items():
            if state.hats.get(axis) == sign:
                out.add(cid)
        return out

    def trigger(self, state: InputState, cid: str) -> float:
        for code, tid in self.triggers.items():
            if tid == cid:
                return max(0.0, state.share(code))
        return 0.0

    def stick(self, state: InputState, side: str) -> tuple[float, float]:
        x = y = 0.0
        for code, (axis, sign) in self.sticks.items():
            if axis == side + "X":
                x = state.share(code) * sign
            elif axis == side + "Y":
                y = state.share(code) * sign
        return x, y
