"""The driver: reads the controller's raw message and drives one clean virtual Xbox pad.

Run with:  python3 -m buff.driver
While it runs, games see only the virtual pad: the controller's own half-decoded
gamepad is grabbed so nothing else reads it. Games' rumble goes back to the controller.
Stop it and everything goes back to how it was.
"""

from __future__ import annotations

import json
import logging
import os
import select
import signal
import sys
import time

from buff import control, device, report, sdnotify, tuning
from buff.pad import VirtualPad
from buff.rumble import Mixer, Motors

log = logging.getLogger("buff")


EFFECTS_PATH = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "buff-effects.json")


def make_pad(mixer: Mixer) -> tuple[VirtualPad, bool]:
    """The virtual pad: the one systemd kept for us across a restart, or a new one.
    The second value says whether systemd is holding it for future restarts."""
    kept = sdnotify.stored_fds().get("pad")
    if kept is not None:
        pad = VirtualPad.adopt(kept)
        try:
            with open(EFFECTS_PATH) as f:
                mixer.restore(json.load(f))
        except (OSError, ValueError, TypeError):
            pass
        log.info("kept the same virtual Xbox pad across the restart")
        return pad, True
    pad = VirtualPad()
    held = sdnotify.store_fd(pad.fd, "pad")
    log.info("virtual Xbox pad ready%s", "" if held else " (not under systemd: a restart "
                                                      "will replace it)")
    return pad, held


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
    """One connection to the controller: from switch-on (or plug-in) to switch-off."""

    def __init__(self, hidraw: str, pad: VirtualPad, cfg: tuning.Config):
        self.node = hidraw
        self.kind = device.connection(hidraw)
        self.fd = os.open(hidraw, os.O_RDONLY | os.O_NONBLOCK)
        self.pad, self.cfg = pad, cfg
        self.decopier = report.Decopier()
        self.motors: Motors | None = None
        try:
            self.motors = Motors(hidraw)
        except OSError as e:
            log.warning("rumble unavailable: %s", e)
        self.commands: control.Commands | None = None
        cmd_node = device.command_hidraw(hidraw)
        if cmd_node:
            try:
                self.commands = control.Commands(cmd_node, control.LINK[self.kind])
            except OSError as e:
                log.warning("command channel unavailable: %s", e)
        self.hidden = device.find_gamepad()
        if self.hidden:
            try:
                self.hidden.grab()  # games stop seeing the half-decoded pad
            except OSError as e:
                log.warning("couldn't hide the controller's own gamepad (%s); "
                            "games may see two controllers", e)
                self.hidden.close()
                self.hidden = None
        self.g5_down = False
        self.last = b""

    def check_eco(self) -> None:
        """Eco mode silences the motors; switch it off if the settings say so."""
        if not self.commands or not self.cfg.keep_eco_off:
            return
        try:
            if self.commands.eco_on():
                self.commands.turn_eco_off()
                log.info("eco mode was on (it silences rumble): switched it off")
        except (OSError, control.CommandError) as e:
            log.warning("couldn't check eco mode: %s", e)

    def handle(self, data: bytes) -> None:
        st = report.parse(data)
        if st is None:
            return
        g5 = "G5" in st.pressed
        if self.g5_down and not g5:
            self.check_eco()  # the controller itself toggles eco mode on a G5 press
        self.g5_down = g5
        st = self.decopier.apply(st)
        lx, ly = tuning.stick(st.lx, st.ly, self.cfg)
        rx, ry = tuning.stick(st.rx, st.ry, self.cfg)
        self.pad.show(lx, ly, rx, ry, tuning.trigger(st.lt, self.cfg),
                      tuning.trigger(st.rt, self.cfg), tuning.outputs(st.pressed, self.cfg))

    def read(self) -> None:
        """Handle the newest message waiting (OSError means the controller went away)."""
        data = None
        while True:
            try:
                chunk = os.read(self.fd, 64)
            except BlockingIOError:
                break
            if not chunk:
                break
            data = chunk
            if data[0] == report.REPORT_ID and data != self.last:
                self.last = data
                self.handle(data)

    def rumble(self, level: tuple[int, int]) -> None:
        if self.motors:
            try:
                self.motors.set(*level)
            except OSError as e:
                log.warning("rumble write failed: %s", e)
                self.motors = None

    def close(self) -> None:
        self.pad.neutral()
        if self.motors:
            self.motors.close()
        if self.commands:
            self.commands.close()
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
    mixer = Mixer()
    pad, held = make_pad(mixer)
    cfg = load_config()
    stamp = config_stamp()
    mixer.gain, mixer.min_ms = cfg.rumble, cfg.min_ms
    session: Session | None = None
    rumbling = False
    quiet_until = 0.0
    next_look = 0.0
    next_check = 0.0
    waiting_said = False
    sdnotify.notify("READY=1")
    try:
        while not stopping:
            now = time.monotonic()
            if now >= next_check:  # settings changed?
                next_check = now + 1
                if config_stamp() != stamp:
                    stamp = config_stamp()
                    cfg = load_config()
                    mixer.gain, mixer.min_ms = cfg.rumble, cfg.min_ms
                    if session:
                        session.cfg = cfg
                        session.check_eco()
                    log.info("settings reloaded")
            if session is None and now >= next_look:
                next_look = now + 1
                node = device.gamepad_hidraw()
                if node is None:
                    if not waiting_said:
                        log.info("controller off or asleep; waiting")
                        waiting_said = True
                else:
                    try:
                        session = Session(node, pad, cfg)
                    except OSError as e:
                        log.warning("couldn't open %s: %s", node, e)
                        next_look = now + 2
                    else:
                        waiting_said = False
                        log.info("controller connected, %s (%s)%s", session.kind, node,
                                 "" if session.hidden else " - its own gamepad is NOT hidden")
                        session.check_eco()
            fds = [pad.fd] + ([session.fd] if session else [])
            ready, _, _ = select.select(fds, [], [], 0.05)
            if pad.fd in ready:
                try:
                    pad.service_ff(mixer)
                except Exception:  # noqa: BLE001 - a bad rumble request must not stop the pad
                    log.exception("rumble request failed")
            if session:
                try:
                    if session.fd in ready:
                        session.read()
                    level = mixer.level()
                    if any(level) and not rumbling and now >= quiet_until:
                        log.info("a game started rumble (heavy %d, light %d, %s)", *level,
                                 f"{mixer.last_length} ms" if mixer.last_length else "no set length")
                        quiet_until = now + 10  # at most one line per 10 s
                    rumbling = any(level)
                    session.rumble(level)
                except OSError:
                    log.info("controller disconnected")
                    session.close()
                    session = None
                    mixer.stop_all()
    finally:
        if session:
            session.close()
        if held:
            # systemd keeps the pad open: a restart takes it back, a real stop removes it.
            pad.neutral()
            try:
                with open(EFFECTS_PATH, "w") as f:
                    json.dump(mixer.dump(), f)
            except OSError:
                pass
        else:
            pad.close()
        log.info("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
