"""How long the controller's battery will last: learned from how fast it's been draining
since it was last charged. Kept on disk, so a driver restart doesn't start over."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "buff" / "battery.json"
KEEP = 12 * 3600       # learn from the last 12 hours at most
MIN_SPAN = 20 * 60     # at least 20 minutes of draining...
MIN_DROP = 3           # ...and 3 points, before guessing
STALE = 30 * 60        # samples older than this (the controller was off) aren't trusted


class Drain:
    """One controller's. The file holds every controller's, by `key`."""

    def __init__(self, path: Path | None = None, key: str = "") -> None:
        self.path, self.key = path or STATE, key
        self.samples: list[tuple[float, int]] = []
        from buff.files import read_json
        data = read_json(self.path).get(key)
        try:
            if data and time.time() - float(data[-1][0]) < STALE:
                self.samples = [(float(t), int(v)) for t, v in data]
        except (ValueError, TypeError, IndexError, KeyError):
            self.samples = []  # damaged: learn afresh

    def add(self, level: int | None, charging: bool, now: float | None = None) -> None:
        now = time.time() if now is None else now
        if level is None:
            return
        if charging or (self.samples and level > self.samples[-1][1]):
            self.samples = []  # charged: start learning again
        elif self.samples and now - self.samples[-1][0] > STALE:
            self.samples = []  # it was off for a while: the gap isn't drain
        if not charging:
            self.samples.append((now, level))
            self.samples = [s for s in self.samples if now - s[0] <= KEEP]
        self.save()

    def hours_left(self) -> float | None:
        """About how many hours are left, or None while it's still learning."""
        if len(self.samples) < 2:
            return None
        (t0, v0), (t1, v1) = self.samples[0], self.samples[-1]
        if t1 - t0 < MIN_SPAN or v0 - v1 < MIN_DROP:
            return None
        per_hour = (v0 - v1) / ((t1 - t0) / 3600)
        return v1 / per_hour if per_hour > 0 else None

    def save(self) -> None:
        from buff.files import read_json
        everyone = {k: v for k, v in read_json(self.path).items() if k != self.key and _fresh(v)}
        everyone[self.key] = self.samples[-400:]
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(everyone))
        except OSError:
            pass


def _fresh(samples) -> bool:
    """Whether another controller's saved samples are still worth keeping."""
    try:
        return time.time() - float(samples[-1][0]) < STALE
    except (ValueError, TypeError, IndexError, KeyError):
        return False


def describe(hours: float | None) -> str:
    if hours is None:
        return ""
    if hours < 1:
        return f"about {max(5, round(hours * 60 / 5) * 5)} min left"
    return f"about {round(hours)} h left" if hours >= 2 else f"about {hours:.1f} h left"


# What the battery is doing, for the app's battery icon: one of these, with a sentence.
CHARGING, FULL, DRAINING, PROBLEM, UNKNOWN = "charging", "full", "draining", "problem", "unknown"
KNOWN_CODES = {0, 1, 2, 3}  # not charging (0 or 2), charging (1), full (3)
STALL = 30 * 60             # charging, yet no gain in this long: something's wrong
CABLE_GRACE = 10 * 60       # on a cable but not charging this long: something's wrong
READ_FAILS = 3              # battery reads failing this many times in a row


class ChargeWatch:
    """Turns the controller's battery level and charging code into a plain state, and
    notices charging problems the controller doesn't report itself."""

    def __init__(self) -> None:
        self.fails = 0
        self.level: int | None = None
        self.code: int | None = None
        self.wired = False
        self.best: int | None = None        # highest level seen while charging
        self.best_at = 0.0
        self.cable_flat_since: float | None = None

    def failed(self) -> None:
        self.fails += 1

    def update(self, level: int, code: int, wired: bool, now: float | None = None) -> None:
        now = time.time() if now is None else now
        self.fails, self.level, self.code, self.wired = 0, level, code, wired
        if code == 1:
            if self.best is None or level > self.best:
                self.best, self.best_at = level, now
        else:
            self.best = None
        if wired and code in (0, 2):
            if self.cable_flat_since is None:
                self.cable_flat_since = now
        else:
            self.cable_flat_since = None

    def state(self, now: float | None = None) -> tuple[str, str]:
        now = time.time() if now is None else now
        if self.fails >= READ_FAILS:
            return PROBLEM, "Can't read the battery: the controller isn't answering."
        if self.level is None or self.code is None:
            return UNKNOWN, "Battery not read yet."
        if self.code not in KNOWN_CODES:
            return PROBLEM, (f"The controller reports a charging fault (code {self.code}). "
                             "Try another cable, port or charger.")
        if self.code == 3:
            return FULL, "Fully charged."
        if self.code == 1:
            if self.level < 100 and now - self.best_at >= STALL:
                return PROBLEM, ("Charging, but the battery hasn't gone up in 30 minutes. "
                                 "Check the cable and charger.")
            return CHARGING, "Charging."
        if self.cable_flat_since is not None and now - self.cable_flat_since >= CABLE_GRACE:
            return PROBLEM, ("On a cable but not charging. Try another cable or USB port; "
                             "some ports don't give enough power.")
        return DRAINING, "On battery."


def state_of(entry: dict) -> tuple[str, str]:
    """(state, sentence) from one controller's entry in the driver's status note."""
    power = entry.get("power")
    if power:
        return power[0], power[1]
    code = entry.get("charging")  # from a driver older than the charge watch
    if code == 1:
        return CHARGING, "Charging."
    if code == 3:
        return FULL, "Fully charged."
    return (DRAINING, "On ") if entry.get("battery") is not None else (UNKNOWN, "")
