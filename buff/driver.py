"""The driver: reads the controller's raw message and drives one clean virtual Xbox pad.

Run with:  python3 -m buff.driver
While it runs, games see only the virtual pad: the controller's own half-decoded
gamepad is grabbed so nothing else reads it. Games' rumble goes back to the controller.
Stop it and everything goes back to how it was.
"""

from __future__ import annotations

import json
from pathlib import Path
import logging
import os
import select
import signal
import sys
import time

from buff import control, device, extras, profiles, report, sdnotify, status, tuning
from buff.pad import VirtualKeyboard, VirtualPad
from buff.rumble import Mixer, Motors

log = logging.getLogger("buff")

SHIFT_KEYS = ("G1", "G2", "G3", "G4")

IDLE_HANDBACK = 600  # seconds without input before the controller gets its own lighting back


EFFECTS_PATH = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "buff-effects.json")


def make_devices(mixer: Mixer) -> tuple[VirtualPad, VirtualKeyboard, extras.VirtualMouse, bool]:
    """The virtual pad and keyboard: the ones systemd kept for us across a restart, or new
    ones. The last value says whether systemd is holding them for future restarts."""
    kept = sdnotify.stored_fds()
    if "pad" in kept:
        pad = VirtualPad.adopt(kept["pad"])
        try:
            with open(EFFECTS_PATH) as f:
                mixer.restore(json.load(f))
        except (OSError, ValueError, TypeError):
            pass
        log.info("kept the same virtual Xbox pad across the restart")
        held = True
    else:
        pad = VirtualPad()
        held = sdnotify.store_fd(pad.fd, "pad")
        log.info("virtual Xbox pad ready%s", "" if held else " (not under systemd: a restart "
                                                          "will replace it)")
    if "kbd" in kept:
        kbd = VirtualKeyboard.adopt(kept["kbd"])
    else:
        kbd = VirtualKeyboard()
        if held:
            sdnotify.store_fd(kbd.fd, "kbd")
    if "mouse" in kept:
        mouse = extras.VirtualMouse.adopt(kept["mouse"])
    else:
        mouse = extras.VirtualMouse()
        if held:
            sdnotify.store_fd(mouse.fd, "mouse")
    return pad, kbd, mouse, held


def chosen_path(appid: str | None) -> Path:
    """The settings to use: a profile picked by hand (tray or controller), else the
    running game's profile, else the default."""
    pick = status.choice()
    if pick == status.DEFAULT:
        return tuning.CONFIG_PATH
    if pick != status.AUTO and profiles.path_for(pick).exists():
        return profiles.path_for(pick)
    return profiles.active(appid)


def config_stamp(path: Path) -> tuple[str, float]:
    try:
        return str(path), path.stat().st_mtime
    except OSError:
        return str(path), 0.0


def load_config(path: Path = tuning.CONFIG_PATH) -> tuning.Config:
    cfg = tuning.load(path)
    for p in cfg.problems:
        log.warning("settings: %s", p)
    return cfg


class Session:
    """One connection to the controller: from switch-on (or plug-in) to switch-off."""

    def __init__(self, hidraw: str, pad: VirtualPad, cfg: tuning.Config,
                 kbd: VirtualKeyboard | None = None, mouse: extras.VirtualMouse | None = None):
        self.node = hidraw
        self.kind = device.connection(hidraw)
        self.fd = os.open(hidraw, os.O_RDONLY | os.O_NONBLOCK)
        self.pad, self.cfg, self.kbd = pad, cfg, kbd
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
        self.hidden = device.find_gamepad(hidraw) or device.find_gamepad()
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
        self.state: report.State | None = None
        self.shift_down: set[str] = set()
        self.macros_down: set[str] = set()
        self.player = extras.MacroPlayer()
        self.mouse = mouse
        self.desktop: extras.Desktop | None = None
        self.active = "default"  # the profile in use (set by the main loop), for G2/G3
        self.buzz_until = 0.0
        self.wake = False  # a shortcut changed the profile choice: the main loop re-checks
        self.soft = False  # in software mode, showing Buff's light colour
        self.shown_light: tuple[int, int, int] | None = None
        self.last_input = time.monotonic()
        self.resting = False  # handed back to the controller after a quiet spell
        self.battery: int | None = None
        self.charge = 0
        self.warned: int | None = None
        self.next_battery = 0.0

    def poll_battery(self, now: float) -> bool:
        """Read the battery once a minute; True if it changed. Warns when it runs low."""
        if not self.commands or now < self.next_battery:
            return False
        self.next_battery = now + 60
        try:
            level, charge = self.commands.battery()
        except (OSError, control.CommandError) as e:
            log.debug("battery read failed: %s", e)
            return False
        changed = (level, charge) != (self.battery, self.charge)
        self.battery, self.charge = level, charge
        message, self.warned = status.battery_warning(
            level, charge in (status.CHARGING, status.FULL) or self.kind == "wired", self.warned)
        if message:
            log.info(message)
            status.notify("Buff: controller battery low", message, urgent=level <= 5)
        return changed

    def check_eco(self) -> None:
        """Eco mode silences the motors; switch it off if the settings say so."""
        if not self.commands or not self.cfg.keep_eco_off:
            return
        try:
            if self.commands.eco_on():
                if self.soft:  # already in software mode: just set it
                    self.commands.set(control.PROP_ECO, 0)
                else:
                    self.commands.turn_eco_off()
                log.info("eco mode was on (it silences rumble): switched it off")
        except (OSError, control.CommandError) as e:
            log.warning("couldn't check eco mode: %s", e)

    def apply_lights(self) -> None:
        """Show the settings' light colour (software mode), or give the controller its own
        lighting back (hardware mode). Never raises."""
        want = None if self.resting else tuning.light_rgb(self.cfg)
        if not self.commands:
            return
        try:
            if want is None:
                if self.soft:
                    self.commands.hardware_mode()
                    self.soft, self.shown_light = False, None
                return
            if not self.soft:
                self.commands.software_mode()
                self.commands.open_lights()
                self.soft = True
            if want != self.shown_light:
                self.commands.write_lights([want] * control.LEDS)
                self.shown_light = want
        except (OSError, control.CommandError) as e:
            log.warning("couldn't set the lights: %s", e)

    def idle_check(self, now: float) -> None:
        """After a quiet spell, hand the controller back so it can go to sleep as usual."""
        if self.soft and not self.resting and now - self.last_input > IDLE_HANDBACK:
            self.resting = True
            self.apply_lights()

    def handle(self, data: bytes) -> None:
        st = report.parse(data)
        if st is None:
            return
        self.last_input = time.monotonic()
        if self.resting:  # back in use: show the colour again
            self.resting = False
            self.apply_lights()
        g5 = "G5" in st.pressed
        if self.g5_down and not g5:
            self.check_eco()  # the controller itself toggles eco mode on a G5 press
        self.g5_down = g5
        st = self.decopier.apply(st)
        now = time.monotonic()
        if "PROFILE" in st.pressed:  # Player is a shift: Player + G1-G4 are Buff's own
            for g in SHIFT_KEYS:
                if g in st.pressed and g not in self.shift_down:
                    self.shift(g)
            self.shift_down = {g for g in SHIFT_KEYS if g in st.pressed}
            st.pressed -= set(SHIFT_KEYS) | {"G5"}
        else:
            self.shift_down = set()
        self.state = st
        self.render(now)

    # ---- what the pad, keyboard and mouse show ---------------------------------------
    def render(self, now: float) -> None:
        st, cfg = self.state, self.cfg
        if st is None:
            return
        if self.desktop:
            self.pad.neutral()
            keys = self.desktop.show(st.lx, st.ly, st.ry, st.rt / 1023, st.pressed,
                                     cfg.mouse_speed, now)
            if self.kbd:
                self.kbd.show(keys)
            return
        outs = tuning.outputs(st.pressed, cfg)
        held_macros = {o for o in outs if o.startswith("macro:")}
        for m in held_macros - self.macros_down:  # a fresh press plays it from the start
            steps = extras.macro_steps(cfg, m)
            if steps:
                self.player.start(steps, now)
        self.macros_down = held_macros
        outs -= held_macros
        if self.player.busy:
            outs |= self.player.current(now)
        lt, rt = tuning.trigger(st.lt, cfg), tuning.trigger(st.rt, cfg)
        if cfg.turbo and not extras.turbo_on(now, cfg.turbo_rate):
            outs -= set(cfg.turbo)
            if "LT" in cfg.turbo:
                lt = 0.0
            if "RT" in cfg.turbo:
                rt = 0.0
        lx, ly = tuning.stick(st.lx, st.ly, cfg)
        rx, ry = tuning.stick(st.rx, st.ry, cfg)
        self.pad.show(lx, ly, rx, ry, lt, rt, outs)
        if self.kbd:
            self.kbd.show({c for c in map(tuning.key_code, outs) if c is not None})

    def busy(self) -> bool:
        """Whether render() must keep running though nothing new arrived."""
        st = self.state
        if st is None:
            return False
        if self.desktop:
            return self.desktop.busy(st.lx, st.ly, st.ry)
        if self.player.busy:
            return True
        if self.cfg.turbo:
            outs = tuning.outputs(st.pressed, self.cfg)
            held = (outs & set(self.cfg.turbo)
                    or ("LT" in self.cfg.turbo and st.lt > 30)
                    or ("RT" in self.cfg.turbo and st.rt > 30))
            if held:
                return True
        return False

    # ---- Player + G-key shortcuts --------------------------------------------------
    def shift(self, g: str) -> None:
        if g == "G1":
            status.choose(status.AUTO)
            self.say("Following the running game's profile")
        elif g in ("G2", "G3"):
            order = [status.DEFAULT] + list(profiles.profiles())
            current = status.choice()
            if current not in order:  # following the game: start from what's in use
                current = self.active if self.active in order else status.DEFAULT
            pick = order[(order.index(current) + (1 if g == "G3" else -1)) % len(order)]
            status.choose(pick)
            self.say("All games (default)" if pick == status.DEFAULT
                     else profiles.profiles().get(pick, pick))
        elif g == "G4":
            if self.desktop:
                self.desktop.mouse.release()
                self.desktop = None
                self.say("Desktop mode off: the controller is a game pad again")
            elif self.mouse:
                self.desktop = extras.Desktop(self.mouse)
                self.say("Desktop mode on: left stick moves the mouse (Player + G4 to stop)")
        self.wake = True

    def say(self, message: str) -> None:
        log.info(message)
        self.buzz_until = time.monotonic() + 0.15
        status.notify("Buff", message)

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
        if time.monotonic() < self.buzz_until:  # a short buzz confirms a shortcut
            level = (max(level[0], 150), max(level[1], 150))
        if self.motors:
            try:
                self.motors.set(*level)
            except OSError as e:
                log.warning("rumble write failed: %s", e)
                self.motors = None

    def close(self) -> None:
        self.pad.neutral()
        if self.desktop:
            self.desktop.mouse.release()
        if self.kbd:
            self.kbd.release_all()
        if self.motors:
            self.motors.close()
        if self.commands:
            if self.soft:
                try:
                    self.commands.hardware_mode()
                except (OSError, control.CommandError):
                    pass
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
    try:
        pad, kbd, mouse, held = make_devices(mixer)
    except Exception as e:  # noqa: BLE001 - say what to do instead of a traceback
        log.error("can't create the virtual Xbox pad (%s). This account needs write access "
                  "to /dev/uinput: run install.sh, then log out and back in. If /dev/uinput "
                  "doesn't exist, load the module with:  sudo modprobe uinput", e)
        return 1
    appid = profiles.running_appid()
    path = chosen_path(appid)
    cfg = load_config(path)
    shown: dict = {}
    next_note = 0.0
    stamp = config_stamp(path)
    next_game = 0.0
    mixer.gain, mixer.min_ms = cfg.rumble, cfg.min_ms
    session: Session | None = None
    rumbling = False
    quiet_until = 0.0
    next_look = 0.0
    next_check = 0.0
    waiting_said = False
    denied = 0
    sdnotify.notify("READY=1")
    try:
        while not stopping:
            now = time.monotonic()
            if now >= next_game or not path.exists():  # profile game started/quit/deleted?
                next_game = now + 2
                appid = profiles.running_appid()
                if chosen_path(appid) != path:
                    path = chosen_path(appid)
                    stamp = None
                    if path == tuning.CONFIG_PATH:
                        log.info("back to the normal settings")
                    else:
                        log.info("%s started: using its profile",
                                 profiles.profiles().get(appid, f"game {appid}"))
            if now >= next_check:  # settings changed?
                next_check = now + 1
                if config_stamp(path) != stamp:
                    stamp = config_stamp(path)
                    cfg = load_config(path)
                    mixer.gain, mixer.min_ms = cfg.rumble, cfg.min_ms
                    if session:
                        session.cfg = cfg
                        session.check_eco()
                        session.apply_lights()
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
                        session = Session(node, pad, cfg, kbd, mouse)
                    except PermissionError as e:
                        # Normal for a second after the controller appears, while the
                        # permission rule is applied; only worth a word if it lasts.
                        denied += 1
                        if denied == 5:
                            log.warning("still can't open %s (%s): is the permission rule "
                                        "installed? Run install.sh, or see the README", node, e)
                        next_look = now + 1
                    except OSError as e:
                        log.warning("couldn't open %s: %s", node, e)
                        next_look = now + 2
                    else:
                        waiting_said = False
                        denied = 0
                        log.info("controller connected, %s (%s)%s", session.kind, node,
                                 "" if session.hidden else " - its own gamepad is NOT hidden")
                        session.check_eco()
                        session.apply_lights()
            if session:
                session.poll_battery(now)
                session.idle_check(now)
                session.active = path.stem if path != tuning.CONFIG_PATH else status.DEFAULT
                if session.wake:  # a Player + G shortcut changed the choice
                    session.wake = False
                    next_game = next_note = 0.0
            if now >= next_note:  # tell the app and tray what changed
                next_note = now + 1
                note = {
                    "connected": session is not None,
                    "connection": session.kind if session else None,
                    "battery": session.battery if session else None,
                    "charging": session.charge if session else None,
                    "profile": None if path == tuning.CONFIG_PATH else path.stem,
                    "profile_name": ("All games (default)" if path == tuning.CONFIG_PATH else
                                     profiles.profiles().get(path.stem, path.stem)),
                    "choice": status.choice(),
                    "game": appid,
                    "desktop": bool(session and session.desktop),
                    "light": ("#%02x%02x%02x" % session.shown_light
                              if session and session.soft and session.shown_light else None),
                }
                if note != shown:
                    shown = note
                    try:
                        status.write(note)
                    except OSError as e:
                        log.debug("couldn't write the status note: %s", e)
            fds = [pad.fd] + ([session.fd] if session else [])
            busy = session is not None and session.busy()
            ready, _, _ = select.select(fds, [], [], 0.008 if busy else 0.05)
            if pad.fd in ready:
                try:
                    pad.service_ff(mixer)
                except Exception:  # noqa: BLE001 - a bad rumble request must not stop the pad
                    log.exception("rumble request failed")
            if session:
                try:
                    if session.fd in ready:
                        session.read()
                    if busy:  # turbo, a macro, or the desktop pointer keeps going
                        session.render(time.monotonic())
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
            kbd.release_all()
            try:
                with open(EFFECTS_PATH, "w") as f:
                    json.dump(mixer.dump(), f)
            except OSError:
                pass
            mouse.release()
        else:
            pad.close()
            kbd.close()
            mouse.close()
        status.clear()
        log.info("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
