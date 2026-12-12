"""Finding the hidden buttons: record the receiver's raw channels, one named button at a time.

The back paddles and side buttons copy other buttons on the normal gamepad channel.
This walks through them on a picture and records everything the receiver sends while
each one is pressed, so the recording labels itself. Read-only apart from the log file.
"""

from __future__ import annotations

import glob
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from buff.mapping import CONFIG_DIR

GAMEPAD_REPORT = 0x06  # the standard gamepad report on the receiver's first channel


@dataclass(frozen=True)
class DStep:
    id: str
    prompt: str
    control: str  # part of the back-view picture to light up ("" = front button)


DSTEPS: list[DStep] = [
    DStep("REST", "Hands off the controller for a few seconds", ""),
    DStep("SAX_L", "Press the LEFT side button 3 times", "SAX_L"),
    DStep("SAX_R", "Press the RIGHT side button 3 times", "SAX_R"),
    DStep("PADDLE_LO", "Press the LEFT back paddle nearest the edge, 3 times", "PADDLE_LO"),
    DStep("PADDLE_LI", "Press the other LEFT back paddle (nearer the middle), 3 times",
          "PADDLE_LI"),
    DStep("PADDLE_RI", "Press the RIGHT back paddle nearer the middle, 3 times", "PADDLE_RI"),
    DStep("PADDLE_RO", "Press the other RIGHT back paddle (nearest the edge), 3 times",
          "PADDLE_RO"),
    DStep("OTHER", "Any other back or side button not pressed yet? 3 times each", "OTHER"),
    DStep("A", "Now press A 3 times, to compare", "A"),
]


def raw_nodes() -> dict[str, str]:
    """The receiver's raw channels while the controller is connected: path -> interface."""
    out = {}
    for h in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        try:
            uevent = Path(h, "device/uevent").read_text()
        except OSError:
            continue
        if any(c in uevent.upper() for c in ("1B1C:00003A08", "1B1C:00003A05")):
            iface = os.path.basename(os.path.realpath(os.path.join(h, "device", "..")))
            out["/dev/" + os.path.basename(h)] = iface
    return out


@dataclass
class Recorder:
    """Keeps every changed report, tagged with the step it arrived in."""

    step: str = "REST"
    rows: list[dict] = field(default_factory=list)
    last: dict[tuple[str, int], bytes] = field(default_factory=dict)
    t0: float = field(default_factory=time.monotonic)
    heard: dict[str, dict] = field(default_factory=dict)  # per step: keys, private

    def _bucket(self) -> dict:
        return self.heard.setdefault(self.step, {"keys": [], "private": 0})

    def raw(self, iface: str, data: bytes) -> None:
        if not data:
            return
        key = (iface, data[0])
        if self.last.get(key) == data:
            return
        self.last[key] = data
        self.rows.append({"t": round(time.monotonic() - self.t0, 3), "step": self.step,
                          "iface": iface, "data": data.hex()})
        if data[0] != GAMEPAD_REPORT:
            self._bucket()["private"] += 1

    def key(self, code: int, value: int) -> None:
        self.rows.append({"t": round(time.monotonic() - self.t0, 3), "step": self.step,
                          "key": code, "value": value})
        if value == 1:
            self._bucket()["keys"].append(code)

    def begin(self, step: str) -> None:
        self.step = step
        self.heard[step] = {"keys": [], "private": 0}

    def save(self, directory: Path = CONFIG_DIR) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / time.strftime("discover-%Y%m%d-%H%M%S.jsonl")
        with path.open("w") as f:
            for row in self.rows:
                f.write(json.dumps(row) + "\n")
        return path
