"""The driver: reads the receiver's raw message and drives one clean virtual Xbox pad.

Run with:  python3 -m buff.driver
While it runs, games see only the virtual pad: the receiver's own half-decoded
gamepad is grabbed so nothing else reads it. Stop it and everything goes back
to how it was.
"""

from __future__ import annotations

import logging
import os
import select
import signal
import sys
import time

from buff import device, report, tuning
from buff.pad import VirtualPad

log = logging.getLogger("buff")


def config_stamp() -> float:
    try:
        return tuning.CONFIG_PATH.stat().st_mtime
    except OSError:
        return 0.0


def load_config() -> tuning.Config:
    cfg = tuning.load()
    for p in cfg.problems:
        log.warning("settings: %s", p)
    return cfg


class Session:
    """One connection to the controller: from switch-on to switch-off."""

    def __init__(self, hidraw: str, pad: VirtualPad, cfg: tuning.Config):
        self.fd = os.open(hidraw, os.O_RDONLY | os.O_NONBLOCK)
        self.pad, self.cfg = pad, cfg
        self.cfg_stamp = config_stamp()
        self.decopier = report.Decopier()
        self.hidden = device.find_gamepad()
        if self.hidden:
            try:
                self.hidden.grab()  # games stop seeing the half-decoded pad
            except OSError as e:
                log.warning("couldn't hide the receiver's own gamepad (%s); "
                            "games may see two controllers", e)
                self.hidden.close()
                self.hidden = None

    def handle(self, data: bytes) -> None:
        st = report.parse(data)
        if st is None:
            return
        st = self.decopier.apply(st)
        lx, ly = tuning.stick(st.lx, st.ly, self.cfg)
        rx, ry = tuning.stick(st.rx, st.ry, self.cfg)
        self.pad.show(lx, ly, rx, ry, tuning.trigger(st.lt, self.cfg),
                      tuning.trigger(st.rt, self.cfg), tuning.outputs(st.pressed, self.cfg))

    def run(self, stop) -> None:
        last = b""
        checked = time.monotonic()
        while not stop():
            ready, _, _ = select.select([self.fd], [], [], 0.5)
            if time.monotonic() - checked > 1:
                checked = time.monotonic()
                self.reload_if_changed()
            if not ready:
                continue
            data = os.read(self.fd, 64)  # OSError here means the controller went away
            if data != last:
                last = data
                self.handle(data)

    def reload_if_changed(self) -> None:
        stamp = config_stamp()
        if stamp != self.cfg_stamp:
            self.cfg_stamp = stamp
            self.cfg = load_config()
            log.info("settings reloaded")

    def close(self) -> None:
        self.pad.neutral()
        if self.hidden:
            try:
                self.hidden.ungrab()
                self.hidden.close()
            except OSError:
                pass
        try:
            os.close(self.fd)
        except OSError:
            pass


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    stopping = []
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopping.append(True))
    pad = VirtualPad()
    log.info("virtual Xbox pad ready; waiting for the controller")
    waiting = False
    try:
        while not stopping:
            node = device.gamepad_hidraw()
            if node is None:
                if not waiting:
                    log.info("controller off or asleep; waiting")
                    waiting = True
                time.sleep(1)
                continue
            waiting = False
            try:
                session = Session(node, pad, load_config())
            except OSError as e:
                log.warning("couldn't open %s: %s", node, e)
                time.sleep(2)
                continue
            log.info("controller connected (%s)%s", node,
                     "" if session.hidden else " - raw gamepad NOT hidden")
            try:
                session.run(lambda: bool(stopping))
            except OSError:
                log.info("controller disconnected")
            finally:
                session.close()
    finally:
        pad.close()
        log.info("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
