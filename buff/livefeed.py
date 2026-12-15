"""Another make's pad, as it arrives, for the app's Test tab and macro recorder.

A SCUF is read by the app directly (its raw channel is shared), but the driver holds other
makes' pads (grabbed, so the game only sees Buff's), so the driver passes their presses on.
Each listener has a socket, buff-live-<name>.sock in the runtime folder, and keeps it fresh
(touches it about once a second) while it wants presses; the driver sends to fresh ones only,
so nothing is sent while nobody looks.
"""
from __future__ import annotations

import json
import os
import socket
import time
from pathlib import Path

from buff import report, status

FRESH_S = 3.0  # a listener's socket touched this recently is listening


def _folder() -> Path:
    return Path(status.RUNTIME)


class Feed:
    """The driver's side."""
    LOOK_S = 0.5

    def __init__(self, folder: Path | None = None) -> None:
        self.folder = folder
        self.checked, self.targets = -9.0, []
        self.sock: socket.socket | None = None

    def wanted(self, now: float) -> bool:
        if now - self.checked >= self.LOOK_S:
            self.checked = now
            wall = time.time()
            found = []
            for p in (self.folder or _folder()).glob("buff-live-*.sock"):
                try:
                    if 0 <= wall - p.stat().st_mtime < FRESH_S:
                        found.append(str(p))
                except OSError:
                    pass
            self.targets = found
        return bool(self.targets)

    def send(self, player: int, st: report.State) -> None:
        self._out({"p": player, "pressed": sorted(st.pressed),
                   "sticks": [st.lx, st.ly, st.rx, st.ry], "triggers": [st.lt, st.rt]})

    GYRO_EVERY = 1 / 30  # s: the gyro reports hundreds of times a second; the app needs few

    def gyro(self, player: int, rate: tuple[float, float]) -> None:
        """The gyro's turning speeds (right, up; degrees a second)."""
        now = time.monotonic()
        if now - getattr(self, "gyro_sent", 0.0) < self.GYRO_EVERY:
            return
        self.gyro_sent = now
        self._out({"p": player, "gyro": [round(rate[0], 1), round(rate[1], 1)]})

    def _out(self, m: dict) -> None:
        if self.sock is None:
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            self.sock.setblocking(False)
        msg = json.dumps(m).encode()
        for t in self.targets:
            try:
                self.sock.sendto(msg, t)
            except OSError:
                pass  # gone, or busy: it catches the next one


def parse(data: bytes) -> report.State | None:
    """A message from the driver, or None if it isn't one."""
    try:
        m = json.loads(data)
        lx, ly, rx, ry = (max(-32768, min(32767, int(v))) for v in m["sticks"])
        lt, rt = (max(0, min(1023, int(v))) for v in m["triggers"])
        pressed = {str(b) for b in m["pressed"]}
    except (ValueError, KeyError, TypeError):
        return None
    return report.State(lx, ly, rx, ry, lt, rt, pressed)


def player_of(data: bytes) -> int | None:
    """Which player's controller a message is about (None: not said)."""
    try:
        p = json.loads(data).get("p")
    except (ValueError, AttributeError):
        return None
    return p if isinstance(p, int) and not isinstance(p, bool) else None


def parse_gyro(data: bytes) -> tuple[float, float] | None:
    """A gyro message's turning speeds, or None if it isn't one."""
    try:
        yaw, pitch = (max(-2000.0, min(2000.0, float(v))) for v in json.loads(data)["gyro"])
    except (ValueError, KeyError, TypeError):
        return None
    return yaw, pitch


class Listener:
    """The app's side: `on_state(State)` for each message while it's started. Call
    poke() about once a second while it should keep coming."""

    def __init__(self, name: str, on_state, parent=None, folder: Path | None = None,
                 on_gyro=None) -> None:
        self.path = (folder or _folder()) / f"buff-live-{name}.sock"
        self.on_state, self.parent, self.on_gyro = on_state, parent, on_gyro
        self.player: int | None = None  # only this player's controller (None: any)
        self.sock: socket.socket | None = None
        self.notifier = None

    @property
    def on(self) -> bool:
        return self.sock is not None

    def start(self) -> bool:
        if self.sock is not None:
            return True
        from PySide6.QtCore import QSocketNotifier
        s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            self.path.unlink(missing_ok=True)
            s.bind(str(self.path))
        except OSError:
            s.close()
            return False
        s.setblocking(False)
        self.sock = s
        self.notifier = QSocketNotifier(s.fileno(), QSocketNotifier.Type.Read, self.parent)
        self.notifier.activated.connect(lambda *_: self.read())
        return True

    def poke(self) -> None:
        if self.sock is not None:
            try:
                os.utime(self.path)
            except OSError:
                pass

    def read(self) -> None:
        last = gyro = None
        while self.sock is not None:
            try:
                data = self.sock.recv(4096)
            except (BlockingIOError, OSError):
                break
            if self.player is not None and player_of(data) != self.player:
                continue
            if b'"gyro"' in data:
                gyro = data
            else:
                last = data
        st = parse(last) if last is not None else None
        if st is not None:
            self.on_state(st)
        rate = parse_gyro(gyro) if gyro is not None else None
        if rate is not None and self.on_gyro is not None:
            self.on_gyro(rate)

    def stop(self) -> None:
        if self.sock is None:
            return
        if self.notifier is not None:
            self.notifier.setEnabled(False)
            self.notifier.deleteLater()
            self.notifier = None
        self.sock.close()
        self.sock = None
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            pass
