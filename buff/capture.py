"""Recording what the driver does, for a few seconds, to attach to a bug report.

The app asks for a recording by writing an end time to START_PATH; the driver then
writes what came in from each controller, what it sent to games, rumble and its log
lines to RECORD_PATH until then. Nothing leaves the computer: the person attaches the
file to an issue if they choose.
"""

from __future__ import annotations

import json
import logging
import os
import time

from buff.status import RUNTIME as _RUNTIME

RUNTIME = str(_RUNTIME)
START_PATH = os.path.join(RUNTIME, "buff-capture")
RECORD_PATH = os.path.join(RUNTIME, "buff-capture.jsonl")
LONGEST = 60  # seconds a recording may still have to run
MAX_LINES = 40000  # about 30 s of busy play; plenty


class Capture:
    def __init__(self) -> None:
        self.until = 0.0
        self.lines = 0
        self.file = None
        self.last: dict = {}

    def check(self, now_wall: float | None = None) -> None:
        """Start or stop, as the app asked (called about once a second)."""
        now_wall = time.time() if now_wall is None else now_wall
        try:
            with open(START_PATH) as f:
                until = float(f.read().strip() or 0)
        except (OSError, ValueError):
            until = 0.0
        if until - now_wall > LONGEST:
            until = 0.0  # the app asks for 30 s: the clock was moved back, so stop
        if until > now_wall and not self.file:
            self.file = open(RECORD_PATH, "w")
            self.lines = 0
            self.last = {}
            self.until = until
            self.write("start", until=until)
        elif self.file and (until <= now_wall or until != self.until):
            self.write("stop")
            self.file.close()
            self.file = None
            try:
                os.remove(START_PATH)
            except OSError:
                pass

    @property
    def active(self) -> bool:
        return self.file is not None

    def write(self, kind: str, **data) -> None:
        if not self.file or self.lines >= MAX_LINES:
            return
        data["t"] = round(time.monotonic(), 4)
        data["k"] = kind
        self.file.write(json.dumps(data, separators=(",", ":")) + "\n")
        self.lines += 1
        if kind in ("start", "stop", "log"):
            self.file.flush()

    def changed(self, kind: str, key, **data) -> None:
        """Write only when this kind of thing (for this key) differs from last time."""
        if not self.file or self.last.get((kind, key)) == data:
            return
        self.last[(kind, key)] = data
        self.write(kind, **data)


CAPTURE = Capture()


class LogToCapture(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        if CAPTURE.active:
            CAPTURE.write("log", msg=record.getMessage(), level=record.levelname)
