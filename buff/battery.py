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
    def __init__(self, path: Path = STATE) -> None:
        self.path = path
        self.samples: list[tuple[float, int]] = []
        try:
            data = json.loads(path.read_text())
            if data and time.time() - data[-1][0] < STALE:
                self.samples = [(float(t), int(v)) for t, v in data]
        except (OSError, ValueError, TypeError, IndexError):
            pass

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
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.samples[-400:]))
        except OSError:
            pass


def describe(hours: float | None) -> str:
    if hours is None:
        return ""
    if hours < 1:
        return f"about {max(5, round(hours * 60 / 5) * 5)} min left"
    return f"about {round(hours)} h left" if hours >= 2 else f"about {hours:.1f} h left"
