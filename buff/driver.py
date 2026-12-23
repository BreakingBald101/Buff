"""The driver: reads each controller's raw message and drives a clean virtual Xbox pad
for each (up to four players).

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
import secrets
import select
import signal
import subprocess
import sys
import threading
import time

from buff import __version__
from buff import audio, awake, battery, caps, control, eq, micfilter, quickmenu, device, extras, profiles, report, sdnotify, linkwatch, pins, soundfix, status, tuning
from buff.capture import CAPTURE, LogToCapture
from buff.pad import VirtualKeyboard, VirtualPad
from buff.rumble import Mixer, Motors

log = logging.getLogger("buff")

SHIFT_KEYS = ("G1", "G2", "G3", "G4")
AUDIO_KEYS = {"DUP": "audio:up", "DDOWN": "audio:down", "DLEFT": "audio:mic"}  # with Player
VOLUME_STEP = 1
VOLUME_DELAY = 0.40
VOLUME_INTERVAL = 0.10
VOLUME_ACTIONS = {"audio:up", "audio:down"}

IDLE_HANDBACK = 600  # seconds without input before the controller gets its own lighting back


RUNTIME = str(status.RUNTIME)  # the login session's private folder
EFFECTS_PATH = os.path.join(RUNTIME, "buff-effects.json")
MAX_PLAYERS = 4
GONE_GRACE = 5.0  # seconds a vanished player 2-4 keeps its pad, in case it's straight back
# A controller switched between wired and wireless shows up on its new connection a moment
# before the old one is reported gone. A newcomer waits this long before it may become
# player 2-4, so a switching controller stays player 1 instead of getting a second pad.
JOIN_WAIT = 3.0



def tune_mixer(m: Mixer, cfg: tuning.Config) -> None:
    m.gain, m.min_ms = cfg.rumble, cfg.min_ms
    m.heavy_gain, m.light_gain = cfg.rumble_heavy, cfg.rumble_light

def effects_path(player: int) -> str:
    return EFFECTS_PATH if player == 1 else os.path.join(RUNTIME, f"buff-effects-{player}.json")


def fd_name(player: int) -> str:
    return "pad" if player == 1 else f"pad{player}"


class SharedKeys:
    """One virtual keyboard shared by every controller: each holds its own keys, and the
    keyboard shows them all together."""

    def __init__(self, kbd: VirtualKeyboard):
        self.kbd = kbd
        self.held: dict[int, set[int]] = {}

    def view(self, owner: int) -> "_KeysView":
        return _KeysView(self, owner)

    def set(self, owner: int, keys: set[int]) -> None:
        self.held[owner] = set(keys)
        self.kbd.show(set().union(*self.held.values()))


class _KeysView:
    def __init__(self, shared: SharedKeys, owner: int):
        self.shared, self.owner = shared, owner

    def show(self, keys: set[int]) -> None:
        self.shared.set(self.owner, keys)

    def release_all(self) -> None:
        self.shared.set(self.owner, set())



class Slot:
    """One player: a virtual pad (with its own rumble) and, while it's on, a controller."""

    def __init__(self, player: int, pad: VirtualPad, mixer: Mixer):
        self.player, self.pad, self.mixer = player, pad, mixer
        self.binding = None
        self.session: Session | None = None
        self.gone_at: float | None = None
        self.rumbling = False
        self.quiet_until = 0.0


def make_pad(player: int, mixer: Mixer, kept: dict[str, int], held: bool) -> VirtualPad:
    """Player N's pad: the one systemd kept across a restart, or a new one."""
    name = fd_name(player)
    if name in kept:
        pad = VirtualPad.adopt(kept[name])
        from buff.files import read_json
        try:
            mixer.restore(read_json(effects_path(player)))
        except (ValueError, TypeError, AttributeError, KeyError):
            mixer.effects.clear()  # damaged: the game sends its rumble effects again
        return pad
    pad = VirtualPad()
    if held:
        sdnotify.store_fd(pad.fd, name)
    return pad


def at_the_screen() -> bool:
    """Is this account the one logged in at the screen? Linux gives access to /dev/uinput
    only then. True when it can't tell, so a real permission problem is still reported."""
    try:
        r = subprocess.run(["loginctl", "show-user", str(os.getuid()), "-p", "State", "--value"],
                           capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return True
    return r.returncode != 0 or r.stdout.strip() not in ("lingering", "online", "opening")


def may_create() -> bool:
    return os.access("/dev/uinput", os.R_OK | os.W_OK)


def wait_for_login(stopping: list, sleep=time.sleep) -> None:
    """With lingering on (services that start at boot), Buff starts before anyone has logged
    in, when it isn't allowed to make the pad yet. Wait quietly instead of failing and being
    restarted every few seconds until then."""
    if may_create() or not os.path.exists("/dev/uinput"):
        return
    if not at_the_screen():
        log.info("nobody is logged in at the screen yet; waiting")
        # Ready, or systemd would give up on a start that takes this long.
        sdnotify.notify("READY=1\nSTATUS=Waiting for you to log in")
        while not stopping and not may_create() and not at_the_screen():
            sleep(2)
        sdnotify.notify("STATUS=")
    for _ in range(20):  # the access follows the login by a moment
        if stopping or may_create():
            return
        sleep(0.25)


def make_devices(mixer: Mixer) -> tuple[VirtualPad, VirtualKeyboard, extras.VirtualMouse, bool]:
    """Player 1's pad, the keyboard and the mouse: the ones systemd kept for us across a
    restart, or new ones. The last value says whether systemd is holding them."""
    kept = sdnotify.stored_fds()
    if "pad" in kept:
        pad = make_pad(1, mixer, kept, True)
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
    made_in = status.choice_game()
    if pick != status.AUTO and made_in and made_in != appid:
        # picked while a game ran, and that game has closed: follow the game again
        log.info("the game the settings were picked in has closed: following the game again")
        try:
            status.choose(status.AUTO)
        except OSError as e:  # (a full or read-only disk: follow the game all the same)
            log.warning("couldn't forget the settings picked by hand: %s", e)
        pick = status.AUTO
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


DESKTOP_PATH = os.path.join(RUNTIME, "buff-desktop")


def desktop_players() -> set[int]:
    """Players in desktop mode, remembered until logout so a driver restart keeps it."""
    try:
        with open(DESKTOP_PATH) as f:
            return {int(x) for x in f.read().split() if x.isdigit()}
    except OSError:
        return set()


def set_desktop(player: int, on: bool) -> None:
    players = desktop_players() - {player} | ({player} if on else set())
    try:
        with open(DESKTOP_PATH, "w") as f:
            f.write(" ".join(map(str, sorted(players))))
    except OSError:
        pass


class OverlayHold:
    def __init__(self, key: str):
        self.key = key
        self.since: float | None = None
        self.fired = False
        self.tap_until = 0.0


class Session:
    """One connection to the controller: from switch-on (or plug-in) to switch-off."""

    def __init__(self, hidraw: str, pad: VirtualPad, cfg: tuning.Config,
                 kbd: VirtualKeyboard | None = None, mouse: extras.VirtualMouse | None = None,
                 others: bool = False):
        self.node = hidraw
        match = device.classify(hidraw)
        if match is None or match.decoder is None:
            raise ValueError(match.reason if match else "not a SCUF gamepad")
        self.match = match
        self.decoder = match.decoder
        self.kind = match.connection
        self.fd = os.open(hidraw, os.O_RDONLY | os.O_NONBLOCK)
        self.motors: Motors | None = None
        self.commands: control.Commands | None = None
        self.link_watch = None
        self.hidden = None
        try:
            self._open(hidraw, pad, cfg, kbd, mouse, others)
        except BaseException:
            self._let_go()  # retried every few seconds: never leave files or a thread open
            raise

    def capabilities(self) -> dict:
        """What this controller can do (see caps): for the app, tray and Quick Menu."""
        if "caps_cache" not in self.__dict__ or self.caps_cache[0] != (self.commands is None,
                                                                       self.motors is None):
            found = caps.of_session(self.decoder, self.commands, self.motors,
                                    getattr(self, "match", None), getattr(self, "sound_jack", False))
            self.caps_cache = ((self.commands is None, self.motors is None), found)
        return self.caps_cache[1]

    def _let_go(self) -> None:
        """Close what a half-made session opened."""
        if self.link_watch:
            self.link_watch.stop()
        for thing in (self.motors, self.commands, self.hidden):
            try:
                if thing:
                    thing.close()
            except OSError:
                pass
        try:
            os.close(self.fd)
        except OSError:
            pass

    def _open(self, hidraw: str, pad, cfg, kbd, mouse, others: bool) -> None:
        self.pad, self.cfg, self.kbd = pad, cfg, kbd
        self.decopier = report.Decopier()
        try:
            self.motors = Motors(hidraw)
        except OSError as e:
            log.warning("rumble unavailable: %s", e)
        cmd_node = device.command_hidraw(hidraw)
        if cmd_node:
            try:
                self.commands = control.Commands(cmd_node, control.LINK[self.kind])
            except OSError as e:
                log.warning("command channel unavailable: %s", e)
        # (self.link_watch: wireless signal, judged by how fast the controller answers)
        if cmd_node and self.kind == "wireless":
            self.link_watch = linkwatch.LinkWatch(cmd_node)
            self.link_watch.start()
        try:  # (looked at once: the app, tray and Quick Menu adapt to it)
            self.sound_jack = caps.has_sound(hidraw)
        except OSError:
            self.sound_jack = False
        self.hidden = device.find_gamepad(hidraw) or (None if others else device.find_gamepad())
        self.private = self.hidden is None and device.private_gamepad()
        if self.hidden:
            try:
                self.hidden.grab()  # games stop seeing the half-decoded pad
            except OSError as e:
                log.warning("couldn't hide the controller's own gamepad (%s); "
                            "games may see two controllers", e)
                self.hidden.close()
                self.hidden = None
        self._ready(mouse)

    OPEN: "set[Session]" = set()  # every session now open (for which one leads the sound)

    def sound_lead(self) -> bool:
        """Does this controller look after the computer's sound (the headset as default,
        the equalizer, the mic)? The lowest-numbered player's does."""
        me = getattr(self, "player_no", 1)
        return not any(o is not self and getattr(o, "player_no", 1) < me
                       for o in list(Session.OPEN))

    def _ready(self, mouse) -> None:
        """What every session starts with."""
        Session.OPEN.add(self)
        self.g5_down = False
        self.last = b""
        self.state: report.State | None = None
        self.shift_down: set[str] = set()
        self.macros_down: set[str] = set()
        self.player = extras.MacroPlayer()
        self.taphold = tuning.TapHold()
        self.kbm_on = False
        self.mouse = mouse
        self.desktop: extras.Desktop | None = None
        self.latched: set[str] = set()
        self.toggle_down: set[str] = set()
        self.active = "default"  # the profile in use (set by the main loop), for G2/G3
        self.buzz_until = 0.0
        self.wake = False  # a shortcut changed the profile choice: the main loop re-checks
        self.soft = False  # in software mode, showing Buff's light colour
        self.shown_light: tuple[tuple[int, int, int], ...] | None = None  # all the lights
        self.last_input = time.monotonic()
        self.resting = False  # handed back to the controller after a quiet spell
        self.many = False  # more than one controller connected (for messages)
        self.firmware = ""
        if self.commands:
            try:
                self.firmware = self.commands.firmware()
            except (OSError, control.CommandError):
                pass
        self.player_no = 1  # which player this controller is (set by the main loop)
        self.battery: int | None = None
        self.charge = 0
        self.warned: int | None = None
        self.next_battery = 0.0

    CHARGE_EVERY = 3.0  # seconds between quick "charging?" checks, wireless
    CHARGE_WAIT = 0.06  # at most this long (wireless answers take 65-100 ms: see mid_play)
    # Every question to the controller holds up the input until it's answered: measured
    # through the wireless receiver, 65-100 ms, a stick hitch a player feels. So the
    # questions that can wait, wait for a pause in play (sticks still, nothing pressed).
    PLAY_PAUSE = 2.0  # seconds without input that count as a pause
    BATTERY_OVERDUE = 600.0  # read the battery mid-play anyway when it's been this long

    def mid_play(self, now: float) -> bool:
        """In use right now: a question to the controller would stall the sticks."""
        return now - getattr(self, "last_input", 0.0) < self.PLAY_PAUSE

    def keep_awake(self, now: float) -> None:
        """[power] awake_with_sound: no sleeping while the headset is in use (see awake.py).
        The timer is changed only in a pause in play (each change stalls the input)."""
        holding = getattr(self, "awake_hold", False)
        wanted = (self.commands and getattr(self, "kind", "") == "wireless"
                  and self.cfg.awake_with_sound and self.cfg.sleep > 0 and self.sound_lead()
                  and not getattr(self, "off_until", 0.0))  # (a Switch off has its own timer)
        watch = getattr(self, "headset_watch", None)
        if not wanted:
            if watch:
                watch.stop()
                self.headset_watch = None
            if holding and not getattr(self, "off_until", 0.0) and not self.mid_play(now):
                self.release_awake("its settings changed")
            return
        if watch is None:
            watch = self.headset_watch = awake.HeadsetWatch()
        watch.tick(now, getattr(self, "node", None))
        if self.mid_play(now):
            return
        if not holding and watch.in_use(now):
            try:
                self.commands.set_sleep(None, soft=self.soft)
            except (OSError, control.CommandError) as e:
                log.debug("couldn't keep the controller awake: %s", e)
                return
            self.awake_hold, self.sleep_now = True, None
            log.info("the headset is in use: the controller stays awake")
        elif holding and watch.unused_for(now) >= self.cfg.sleep * 60:
            self.release_awake(f"the headset unused for {self.cfg.sleep} min")

    def release_awake(self, why: str) -> None:
        """Put the setting's sleep timer back after keep_awake. Never raises."""
        want = None if self.cfg.sleep == 0 else self.cfg.sleep if self.cfg.sleep > 0 else 15
        try:
            self.commands.set_sleep(want, soft=self.soft)
        except (OSError, control.CommandError) as e:
            log.debug("couldn't put the sleep timer back: %s", e)
            return
        self.awake_hold, self.sleep_now = False, want
        log.info("%s: the sleep timer is back (%s)", why, "never" if want is None else f"{want} min")

    def watch_charge(self, now: float) -> None:
        """A cable plugged in (or out) while wireless doesn't reconnect the controller, so
        the once-a-minute battery read was slow to show it. Ask just "charging?" every few
        seconds, and read the whole battery at once when that changes."""
        if not self.commands or getattr(self, "kind", "") != "wireless" \
                or now < getattr(self, "next_charge", 0.0) or self.busy() or self.mid_play(now):
            return  # (mid-play: asked at the next pause; the battery read sees it too)
        self.next_charge = now + self.CHARGE_EVERY
        try:
            code = self.commands.charge_state(self.CHARGE_WAIT)
        except OSError:
            return
        if code is not None and getattr(self, "charge", None) is not None and code != self.charge:
            log.info("charging %s", "started" if code == status.CHARGING else
                     "finished" if code == status.FULL else "stopped")
            self.next_battery = 0.0  # read it all now: level, notices, the app's display
            self.poll_battery(now)

    def poll_battery(self, now: float) -> bool:
        """Read the battery once a minute, in a pause in play (see mid_play), or mid-play
        if it's overdue; True if it changed. Warns when it runs low."""
        if not self.commands or now < self.next_battery:
            return False
        if self.battery is not None and self.mid_play(now) \
                and now - getattr(self, "battery_read", now) < self.BATTERY_OVERDUE:
            return False
        self.next_battery = now + 60
        self.battery_read = now
        if not hasattr(self, "charge_watch"):
            self.charge_watch = battery.ChargeWatch()
        try:
            level, charge = self.commands.battery()
        except (OSError, control.CommandError) as e:
            log.debug("battery read failed: %s", e)
            self.charge_watch.failed()
            return False
        return self.battery_now(level, charge)

    def battery_now(self, level: int | None, charge) -> bool:
        """A fresh battery reading: warnings, the light, the tray badge."""
        if not hasattr(self, "charge_watch"):
            self.charge_watch = battery.ChargeWatch()
        if level is not None and self.battery is not None and self.battery - level >= 20 \
                and getattr(self, "doubted", None) != level:
            # A battery doesn't lose a fifth in one go: a garbled reading (seen: 0% and a
            # "charging fault" at 43%) is believed only if the next one says it too.
            self.doubted = level
            log.debug("battery read %s%% after %s%%: waiting for the next reading", level, self.battery)
            return False
        self.doubted = None
        before = self.charge_watch.state()[0]
        self.charge_watch.update(level, charge, self.kind == "wired")
        state, why = self.charge_watch.state()
        who = f"Player {self.player_no}'s controller" if self.many else "The controller"
        if state == battery.PROBLEM and before != battery.PROBLEM:
            log.info("charging problem: %s", why)
            status.notify("Buff: charging problem", f"{who}: {why}")
        if state == battery.FULL and before == battery.CHARGING:
            log.info("fully charged")
            status.notify("Buff: fully charged", f"{who} is fully charged. You can unplug it.")
        changed = (level, charge) != (self.battery, self.charge)
        self.battery, self.charge = level, charge
        if changed and self.cfg.light_mode == "battery":
            self.apply_lights()
        if not hasattr(self, "drain"):  # each controller's drain is learned on its own
            self.drain = battery.Drain(key=self.identity())
        self.drain.add(level, charge in (status.CHARGING, status.FULL) or self.kind == "wired")
        message = None
        if level is not None:
            message, self.warned = status.battery_warning(
                level, charge in (status.CHARGING, status.FULL) or self.kind == "wired", self.warned)
        if message:
            who = f"player {self.player_no}'s controller" if self.many else "controller"
            log.info("%s: %s", who, message)
            status.notify(f"Buff: {who} battery low", message)
            popup(("Player %d: " % self.player_no if self.many else "") + message)
        if changed and getattr(self, "player_no", 1) == 1:
            charging = charge in (status.CHARGING, status.FULL) or self.kind == "wired"
            battery_badge(level if level is not None and level <= 15 and not charging else None)
        return changed

    def check_signal(self, now: float) -> None:
        """While playing, say once when the wireless signal turns weak; again only after
        it has recovered."""
        sig = self.link_watch.summary() if getattr(self, "link_watch", None) else None
        if not sig:
            return
        if sig["bars"] == 3:
            self.signal_warned = False
        elif (sig["bars"] == 1 and not getattr(self, "signal_warned", False)
              and now - self.last_input < 30):
            self.signal_warned = True
            log.info("weak wireless signal (%s ms, %d of %d checks missed)",
                     sig["ms"], sig["missed"], sig["of"])
            popup(("Player %d: " % self.player_no if self.many else "")
                  + "Weak wireless signal: move closer to the receiver")

    MODE_EVERY = 30.0  # seconds between checks that the controller is in the mode Buff set

    def check_mode(self, now: float, resumed: bool = False) -> None:
        """Is the controller still in the mode Buff left it in? A suspend and resume, a
        reset, or another program can put it back in hardware mode while Buff thinks it
        shows Buff's light (and reads the extra buttons the software-mode way), or leave
        it in software mode with nobody driving its light. Put it right."""
        if not self.commands or (not resumed and now < getattr(self, "next_mode", 0.0)):
            return
        if not resumed and self.mid_play(now):
            return  # a slow answer mustn't stall the input; asked at the next pause
        self.next_mode = now + self.MODE_EVERY
        if now < getattr(self, "finding_until", 0.0):
            return  # flashing for "find my controller": it's ours on purpose
        try:
            soft_now = self.commands.mode() == control.SOFTWARE
        except (OSError, control.CommandError) as e:
            log.debug("couldn't read the controller's mode: %s", e)
            return
        if soft_now == bool(self.soft):
            return
        log.info("the controller was put in %s mode behind Buff's back%s: setting it again",
                 "software" if soft_now else "hardware", " (after a resume)" if resumed else "")
        self.soft, self.shown_light, self.soft_pressed = soft_now, None, set()
        self.apply_lights()  # Buff's light again; or, if Buff shows none, its own back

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

    def identity(self) -> str:
        """What tells this controller from others: its local key, else its model."""
        match = getattr(self, "match", None)
        return (getattr(self, "instance", None)
                or (pins.ident(match.vendor, match.product) if match else "controller"))

    def power_off(self, now: float) -> bool:
        """Switch a wireless controller off, as there's no command for it: its own sleep
        timer, set to a few seconds, does it once it's put down. The real timer is kept
        in a file and put back when it next connects (even after a reboot). Never
        raises; False if it can't (on the cable it's powered by USB and stays on)."""
        if not self.commands or getattr(self, "kind", "") != "wireless":
            return False
        try:
            saved = saved_timers()
            if self.identity() not in saved:  # a second press mustn't save the short one
                on, ms = self.commands.sleep_timer()
                save_timers(saved | {self.identity(): {"on": on, "ms": ms}})
            self.resting = True  # it only goes to sleep by itself in its own (hardware) mode
            self.apply_lights()
            self.commands.set_sleep_ms(True, OFF_TIMER_MS, soft=self.soft)
        except (OSError, control.CommandError) as e:
            log.warning("couldn't switch the controller off: %s", e)
            self.restore_sleep()
            return False
        self.off_until = now + OFF_WAIT
        log.info("switching player %d's controller off: it goes when it's put down",
                 getattr(self, "player_no", 1))
        return True

    def restore_sleep(self) -> None:
        """Put back the sleep timer a switch-off replaced. Never raises."""
        self.off_until = 0.0
        timers = saved_timers()
        mine = next((k for k in (self.identity(), ANY_CONTROLLER) if k in timers), None)
        if not self.commands or mine is None:
            return
        on, ms = timers[mine].get("on"), timers[mine].get("ms")
        if not isinstance(on, bool) or not isinstance(ms, int):
            on, ms = True, 15 * 60000  # damaged: a sensible timer, not seconds or never
        elif on and ms < 60000:
            ms = 15 * 60000  # never put a short one back
        try:
            self.commands.set_sleep_ms(on, ms, soft=self.soft)
        except (OSError, control.CommandError) as e:
            log.warning("couldn't put the sleep timer back yet: %s", e)
            return
        del timers[mine]  # (another controller's may still be waiting)
        try:
            save_timers(timers)
        except OSError as e:
            log.warning("couldn't tidy the saved sleep timers: %s", e)
        log.info("sleep timer put back after switching off")

    def off_check(self, now: float) -> None:
        """Still on well after a switch-off: it was picked up again, so keep it on."""
        if getattr(self, "off_until", 0.0) and now > self.off_until:
            self.restore_sleep()
            status.notify("Controller stayed on",
                          "It was used before it could switch off. Put it down and try again.")

    def apply_sleep(self) -> None:
        """Set the controller's sleep timer to the settings' choice. Wireless only (it's
        about the battery); never raises."""
        if self.commands and not getattr(self, "off_until", 0.0):
            self.restore_sleep()  # after a switch-off, whatever the connection
        if not self.commands or getattr(self, "kind", "") != "wireless":
            return
        try:
            now = self.commands.sleep_minutes()
            if now == 0 and not getattr(self, "off_until", 0.0):
                # Seconds, not minutes: left over from a Switch off whose real timer is lost
                self.commands.set_sleep_ms(True, 15 * 60000, soft=self.soft)
                now = 15
            self.sleep_now = now
            if self.cfg.sleep < 0:
                return
            want = None if self.cfg.sleep == 0 or getattr(self, "awake_hold", False) else self.cfg.sleep
            if want != now:
                self.commands.set_sleep(want, soft=self.soft)
                self.sleep_now = want
                log.info("sleep timer set to %s", "never" if want is None else f"{want} min")
        except (OSError, control.CommandError) as e:
            log.warning("couldn't set the sleep timer: %s", e)

    def apply_lights(self) -> None:
        """Show the settings' light colour (software mode), or give the controller its own
        lighting back (hardware mode). Never raises."""
        want = None if self.resting else tuning.light_rgb(self.cfg, self.player_no, self.dimmed,
                                                           getattr(self, "react", 0.0),
                                                           getattr(self, "battery", None),
                                                           time.monotonic())
        if getattr(self, "menu_open", False) and _global("light"):
            want = MENU_LIGHT  # inputs are going to the menu, not the game
        flags = self.indicator_flags() if self.cfg.indicators and not self.resting else set()
        frame = tuple(tuning.light_frame(want, flags, time.monotonic(), control.LEDS) or ()) or None
        if not self.commands:
            return
        try:
            if frame is None:
                if self.soft:
                    self.commands.hardware_mode()
                    self.soft, self.shown_light = False, None
                    self.soft_pressed = set()
                return
            if not self.soft:
                self.commands.software_mode()
                self.commands.open_lights()
                self.soft = True
            if frame != self.shown_light:
                self.commands.write_lights(list(frame))
                self.shown_light = frame
        except (OSError, control.CommandError) as e:
            log.warning("couldn't set the lights: %s", e)

    def indicator_flags(self) -> set[str]:
        flags = set()
        if getattr(self, "recording", None) is not None:
            flags.add("recording")
        if getattr(self, "player_no", 1) == 1:
            if _PTT["talking"]:
                flags.add("talking")
            elif _MIC["muted"]:
                flags.add("muted")
        return flags

    @property
    def dimmed(self) -> bool:
        charge, battery = getattr(self, "charge", 0), getattr(self, "battery", None)
        on_power = charge in (status.CHARGING, status.FULL) or getattr(self, "kind", "") == "wired"
        return tuning.dim_light(self.cfg, time.monotonic() - self.last_input, battery, on_power)

    def rainbow_tick(self, now: float) -> None:
        """Keep the fading rainbow moving (about 8 updates a second)."""
        if not self.soft or self.resting or now - getattr(self, "rainbow_at", 0.0) < 0.125:
            return
        c = self.cfg
        if c.light_mode == "rainbow" or (c.light_mode == "controller"
                                         and tuning.stops_own_jobs(c)):
            self.rainbow_at = now
            self.apply_lights()

    def idle_check(self, now: float) -> None:
        """After a quiet spell, hand the controller back so it can go to sleep as usual;
        before that, dim the light if the settings ask."""
        if self.soft and not self.resting and now - self.last_input > IDLE_HANDBACK:
            self.resting = True
            self.apply_lights()
        elif not self.resting and (self.soft or (self.cfg.indicators and self.indicator_flags())):
            self.apply_lights()  # only writes if the colour changed (dimming, indicators)
        if (_PTT["on"] or self.cfg.indicators) and now - _MIC["checked"] > 3:
            _MIC["checked"] = now
            def look() -> None:
                muted = audio.muted("source", audio.source())
                _MIC["muted"] = bool(muted)
                if _PTT["on"] and not _PTT["talking"] and muted is False:
                    _sync_mic()  # a mic that appeared after the controller
            audio.background(look)

    def handle(self, data: bytes) -> None:
        st = self.decoder.parse(data)
        if st is None:
            return
        self.watch_headset(data)
        self.take(st, data.hex())

    def take(self, st: report.State, raw: str = "") -> None:
        """The controller's state now, from whichever reader."""
        if self.soft:  # software mode: the extra buttons come on the command channel
            st.pressed |= getattr(self, "soft_pressed", set())
        if CAPTURE.active:
            CAPTURE.write("in", p=self.player_no, raw=raw, pressed=sorted(st.pressed),
                          sticks=[st.lx, st.ly, st.rx, st.ry], triggers=[st.lt, st.rt])
        was_dim = self.soft and self.cfg.dim_idle and self.dimmed
        self.last_input = time.monotonic()
        self.found_by(st.pressed, self.last_input)
        if self.resting or was_dim:  # back in use: show the colour again
            self.resting = False
            self.apply_lights()
        g5 = "G5" in st.pressed
        if self.g5_down and not g5:
            self.check_eco()  # the controller itself toggles eco mode on a G5 press
        self.g5_down = g5
        st = self.decopier.apply(st)
        now = time.monotonic()
        menu, history = self.overlay_buttons()
        if (history == "CHORD" and tuning.overlay_key(menu) not in ("HOME", "LS")
                and {"HOME", "LS"} <= st.pressed):
            history = "CHORD"
            self.history_chord = True
            st.pressed.add("CHORD")
        if getattr(self, "history_chord", False):
            self.history_chord = bool({"HOME", "LS"} & st.pressed)
            st.pressed.difference_update(("HOME", "LS"))
        self.take_menu_button(st, now, menu)
        self.take_history_button(st, history, now)
        self.own_jobs(st)
        self.player_shortcuts(st)
        self.show_history(st)
        self.record_step(st, now)
        self.state = st
        self.render(now)

    # ---- what the pad, keyboard and mouse show ---------------------------------------
    def release_voice(self) -> None:
        if self in _talkers:
            push_to_talk(False, self)
        getattr(self, "audio_down", set()).discard("audio:ptt")

    def change_config(self, cfg: tuning.Config) -> None:
        self.release_voice()
        self.cancel_volume()
        self.own_volume = set()
        self.cfg = cfg
        self.latched, self.toggle_down = set(), set()
        self.taphold = tuning.TapHold()
        self.player = extras.MacroPlayer()
        self.refresh_output = self.state is not None

    def render(self, now: float) -> None:
        self.refresh_output = False
        st, cfg = self.state, self.cfg
        if st is None:
            return
        if getattr(self, "overlay_holds", None):
            self.home_hold(st, now)
        if getattr(self, "wait_confirm_release", False):
            if "A" in st.pressed:
                return
            self.wait_confirm_release = False
        if self.menu_step(st, now):  # the quick menu has the controller: the game gets nothing
            self.release_voice()
            if self.mouse:
                self.mouse.release()
            self.pad.neutral()
            if self.kbd:
                self.kbd.show(set())
            return
        if self.desktop:
            self.repeat_volume(now)
            self.release_voice()
            self.pad.neutral()
            keys = self.desktop.show(st.lx, st.ly, st.ry, st.rt / 1023, st.pressed,
                                     cfg.mouse_speed, now)
            if CAPTURE.active:
                CAPTURE.changed("desktop", self.player_no, keys=sorted(keys))
            if self.kbd:
                self.kbd.show(keys)
            return
        pressed, held = self.tap_hold().apply(st.pressed, cfg, now)
        outs = tuning.outputs(pressed, cfg) | held
        held_macros = {o for o in outs if o.startswith("macro:")}
        for m in held_macros - self.macros_down:  # a fresh press plays it from the start
            steps = extras.macro_steps(cfg, m)
            if steps:
                self.player.start(steps, now)
        self.macros_down = held_macros
        outs -= held_macros
        held_audio = {o for o in outs if o in tuning.AUDIO_TARGETS}
        was = getattr(self, "audio_down", set())
        if ("audio:ptt" in held_audio) != ("audio:ptt" in was):
            push_to_talk("audio:ptt" in held_audio, self)
        for a in held_audio - was - {"audio:ptt"}:
            self.audio_action(a)
        self.repeat_volume(now, held_audio)
        self.audio_down = held_audio
        outs -= held_audio
        if self.player.busy:
            outs |= self.player.current(now)
        lt, rt = tuning.trigger(st.lt, cfg), tuning.trigger(st.rt, cfg)
        if cfg.toggle:
            outs, lt, rt = self.latch(outs, lt, rt)
        if cfg.turbo and not extras.turbo_on(now, cfg.turbo_rate):
            outs -= set(cfg.turbo)
            if "LT" in cfg.turbo:
                lt = 0.0
            if "RT" in cfg.turbo:
                rt = 0.0
        lx, ly, rx, ry = tuning.sticks(st.lx, st.ly, st.rx, st.ry, st.pressed, cfg)
        keys = {c for c in map(tuning.key_code, outs) if c is not None}
        if cfg.kbm and getattr(self, "mouse", None):
            self.kbm_on = True
            keys |= extras.keyboard_mode(self.mouse, lx, ly, rx, ry, lt, rt, cfg.look_speed, now)
            lx = ly = rx = ry = 0
            lt = rt = 0.0
        elif getattr(self, "kbm_on", False):
            self.kbm_on = False
            if self.mouse:
                self.mouse.release()
        self.pad.show(lx, ly, rx, ry, lt, rt, outs)
        if CAPTURE.active:
            CAPTURE.changed("out", self.player_no, pressed=sorted(outs),
                            sticks=[lx, ly, rx, ry], triggers=[round(lt, 3), round(rt, 3)])
        if self.kbd:
            self.kbd.show(keys)

    def latch(self, outs: set[str], lt: float, rt: float) -> tuple[set[str], float, float]:
        """Toggle buttons: each fresh press flips them on or off."""
        wanted = set(self.cfg.toggle)
        down = (outs & wanted) | ({"LT"} & wanted if lt > 0.5 else set()) \
            | ({"RT"} & wanted if rt > 0.5 else set())
        self.latched = (self.latched ^ (down - self.toggle_down)) & wanted
        self.toggle_down = down
        outs = (outs - wanted) | (self.latched - {"LT", "RT"})
        if "LT" in wanted:
            lt = 1.0 if "LT" in self.latched else 0.0
        if "RT" in wanted:
            rt = 1.0 if "RT" in self.latched else 0.0
        return outs, lt, rt

    def tap_hold(self) -> tuning.TapHold:
        if "taphold" not in self.__dict__:  # (test sessions skip __init__)
            self.taphold = tuning.TapHold()
        return self.taphold

    def busy(self) -> bool:
        """Whether render() must keep running though nothing new arrived."""
        st = self.state
        if st is None:
            return False
        if getattr(self, "refresh_output", False):
            return True
        if getattr(self, "menu_open", False):
            return True  # held d-pad repeats, and closing by itself when left alone
        if getattr(self, "volume_direction", None):
            return True
        if self.home_waiting(time.monotonic()):
            return True  # the Guide/PS hold, or its tap, is timed
        if self.desktop:
            return self.desktop.busy(st.lx, st.ly, st.ry)
        if self.player.busy or self.tap_hold().busy:
            return True
        if getattr(self.cfg, "kbm", False) and any(abs(v) / 32768 >= extras.STICK_DEADZONE
                                for v in (st.lx, st.ly, st.rx, st.ry)):
            return True  # the view keeps turning while a stick is held over
        if self.cfg.turbo:
            outs = tuning.outputs(st.pressed, self.cfg)
            outs |= getattr(self, "latched", set())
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
            self.toggle_desktop()
        self.wake = True

    def toggle_desktop(self) -> None:
        """Desktop mode on or off: the sticks and buttons drive the mouse and keyboard."""
        if self.desktop:
            self.desktop.mouse.release()
            self.desktop = None
            self.say("Desktop mode off: the controller is a game pad again")
        elif self.mouse:
            self.desktop = extras.Desktop(self.mouse)
            has = self.buttons() or set()
            how = "Player + G4" if {"PROFILE", "G4"} <= has else "the Quick Menu"
            self.say(f"Desktop mode on: left stick moves the mouse ({how} to stop)")
        self.release_voice()
        self.refresh_output = True
        set_desktop(self.player_no, self.desktop is not None)

    # ---- the quick menu ------------------------------------------------------------------
    NAV = {"DUP": "up", "DDOWN": "down", "DLEFT": "left", "DRIGHT": "right", "A": "a", "B": "b"}

    def take_menu_button(self, st: report.State, now: float, choice: str | None = None) -> None:
        """The quick menu's button opens and closes it, and never reaches the game."""
        b = choice or self.menu_button()
        if "PROFILE" in st.pressed and tuning.overlay_key(b) in SHIFT_KEYS:
            getattr(self, "overlay_holds", {}).pop("menu", None)
            self.menu_btn_down = tuning.overlay_key(b) in st.pressed
            return  # Player combinations belong to player_shortcuts
        if self.take_hold("menu", b, st, now):
            return
        down = b != "none" and b in st.pressed
        st.pressed.discard(b)
        if down and not getattr(self, "menu_btn_down", False) \
                and now - getattr(self, "menu_toggled", -9.0) >= TOGGLE_GAP:
            # (switching the light to software mode makes the controller send the same press
            # again a moment later, on its command channel: that one is ignored)
            self.menu_toggled = now
            log.info("quick menu button %s pressed: menu %s", b,
                     "open, closing it" if getattr(self, "menu_open", False) else "closed, opening it")
            if getattr(self, "menu_open", False):
                self.menu_close()
            else:
                self.menu_try_open(st, now)
        self.menu_btn_down = down

    def overlay_buttons(self) -> tuple[str, str]:
        """Resolve global preferences against this player's actual inputs."""
        menu, history = menu_button() or "none", _global("history") or "none"
        has = self.buttons()
        if has is None:
            return ("G1" if menu == tuning.AUTO_MENU else menu,
                    "none" if history == tuning.AUTO_MENU else history)
        auto_menu = menu != "none" and tuning.overlay_key(menu) not in has
        auto_history = history != "none" and tuning.overlay_key(history) not in has
        if auto_menu:
            order = ("G1", "HOME", "VIEW", "MENU", "LS", "RS", "A")
            menu = next((k for k in order if k in has and k != tuning.overlay_key(history)), "none")
        if auto_history:
            if history != tuning.AUTO_MENU and {"HOME", "LS"} <= has and menu != "HOME":
                history = "CHORD"
            else:
                history = "none"
        return menu, "none" if tuning.same_shortcut(menu, history) else history

    def menu_button(self) -> str:
        return self.overlay_buttons()[0]

    def history_button(self) -> str:
        return self.overlay_buttons()[1]

    def buttons(self) -> set[str] | None:
        """The buttons this controller has (None: not known yet)."""
        decoder = getattr(self, "decoder", None)
        if decoder is None:
            return None
        cached = getattr(self, "buttons_cache", None)
        if cached is None or cached[0] is not decoder:  # (asked on every message: kept)
            buttons = set(caps.buttons_of(decoder))
            self.buttons_cache = cached = (decoder, buttons)
        return cached[1]

    def take_hold(self, action: str, choice: str, st: report.State, now: float) -> bool:
        """Only explicit holds defer a press. A short tap is replayed to the game."""
        if not hasattr(self, "overlay_holds"):
            self.overlay_holds = {}
        if not choice.endswith("_HOLD"):
            self.overlay_holds.pop(action, None)
            return False
        key = tuning.overlay_key(choice)
        hold = self.overlay_holds.get(action)
        if hold is None or hold.key != key:
            hold = self.overlay_holds[action] = OverlayHold(key)
        down = key in st.pressed
        st.pressed.discard(key)
        if down and hold.since is None:
            hold.since = now
            hold.fired = False
        self.home_hold(st, now, action)
        if not down and hold.since is not None:
            if not hold.fired:
                hold.tap_until = now + tuning.TAP_S
                st.pressed.add(key)
            hold.since = None
        return True

    def home_hold(self, st: report.State, now: float, only: str | None = None) -> None:
        """Advance both optional hold timers even when there are no new reports."""
        for action, hold in self.overlay_holds.items():
            if only and only != action:
                continue
            if hold.since is not None and not hold.fired and now - hold.since >= tuning.HOME_HOLD_S:
                hold.fired = True
                if action == "menu":
                    self.toggle_menu(st, now, "held " + hold.key)
                else:
                    self.toggle_history()
            if now < hold.tap_until:
                st.pressed.add(hold.key)
            else:
                st.pressed.discard(hold.key)

    def home_waiting(self, now: float) -> bool:
        return any((h.since is not None and not h.fired) or now < h.tap_until
                   for h in getattr(self, "overlay_holds", {}).values())

    def toggle_menu(self, st: report.State, now: float, why: str) -> None:
        log.info("quick menu %s: menu %s", why,
                 "open, closing it" if getattr(self, "menu_open", False) else "closed, opening it")
        if getattr(self, "menu_open", False):
            self.menu_close()
        else:
            self.menu_try_open(st, now)

    OWN_ACTIONS = {"G2": "audio:down", "G3": "audio:up", "G4": "audio:mute"}

    def own_jobs(self, st: report.State) -> None:
        """In software mode (Buff's lights) the controller stops doing G2-G4's own jobs,
        headset volume and mute: Buff does them then, for those left unassigned."""
        down = {g for g in self.OWN_ACTIONS if g in st.pressed} if self.soft else set()
        self.own_volume = getattr(self, "own_volume", set()) & down
        if "PROFILE" in st.pressed:
            self.own_volume.clear()
        for g in down - getattr(self, "own_down", set()):
            if self.cfg.buttons.get(g, "none") == "none" and g not in self.cfg.double and g not in self.cfg.hold and g != self.menu_button() \
                    and g != _global("history") and "PROFILE" not in st.pressed:
                self.audio_action(self.OWN_ACTIONS[g])
                if self.OWN_ACTIONS[g] in VOLUME_ACTIONS:
                    self.own_volume.add(g)
        self.own_down = down

    def send_overlay(self, message):
        if message.get("menu") == "open" or message.get("history") == "on":
            menu, history = self.overlay_buttons()
            choice = menu if "menu" in message else history
            if choice not in (menu_button(), _global("history")) or choice.endswith("_HOLD") \
                    or choice in ("HOME", "VIEW", "MENU"):
                key = tuning.overlay_key(choice)
                label = key
                message = dict(message, shortcut=("Hold " if key != choice else "") + label)
        player = getattr(self, "player_no", 1)
        return quickmenu.send(message if player == 1 else dict(message, player=player))

    def take_history_button(self, st: report.State, choice: str | None = None,
                            now: float | None = None) -> None:
        """The button history's button shows or hides it, and never reaches the game."""
        b = choice or self.history_button()
        if now is None:
            now = time.monotonic()
        if self.take_hold("history", b, st, now):
            return
        down = b != "none" and b in st.pressed
        st.pressed.discard(b)
        if down and not getattr(self, "history_btn_down", False):
            self.history_press(now)
        self.history_btn_down = down

    def history_press(self, now: float) -> None:
        if now - getattr(self, "history_toggled", -9.0) >= TOGGLE_GAP:
            self.history_toggled = now
            self.toggle_history()

    def toggle_history(self) -> None:
        self.history_on = not getattr(self, "history_on", False)
        self.history_prev = frozenset()
        log.info("player %d button history %s", getattr(self, "player_no", 1),
                 "on" if self.history_on else "off")
        if not self.send_overlay({"history": "on" if self.history_on else "off"}):
            self.history_on = False
            self.say("The button history needs Buff's tray program running")

    def show_history(self, st: report.State) -> None:
        if not getattr(self, "history_on", False):
            return
        now = input_labels(st, _global("history_rstick"))
        fresh = now - self.history_prev
        if fresh or now != self.history_prev:
            self.send_overlay({"history": "input", "new": ordered(fresh), "held": ordered(now)})
        self.history_prev = now

    def menu_try_open(self, st: report.State, now: float) -> None:
        if not self.send_overlay({"menu": "open"}):
            self.say("The Quick Menu Overlay needs Buff's tray program running: open Buff once, "
                     "or log out and back in")
            return
        self.cancel_volume()
        # Pending taps and macro steps belong to gameplay before the overlay opened.
        self.taphold = tuning.TapHold()
        self.player = extras.MacroPlayer()
        self.menu_open = True
        self.menu_last = now
        self.apply_lights()
        self.nav_down = {self.NAV[b] for b in self.NAV if b in st.pressed}  # not pressed anew
        self.nav_next: dict[str, float] = {}
        self.nav_since: dict[str, float] = {}

    def menu_close(self) -> None:
        if getattr(self, "menu_open", False):
            self.menu_open = False
            sent = self.send_overlay({"menu": "close"})
            log.info("quick menu closed%s", "" if sent else " (the overlay didn't get it)")
            self.apply_lights()

    def menu_step(self, st: report.State, now: float) -> bool:
        """While the menu is open: pass the d-pad (or left stick), A and B to it, with held
        directions repeating. True while it's open."""
        if not getattr(self, "menu_open", False):
            return False
        held = {self.NAV[b] for b in self.NAV if b in st.pressed}
        ly, lx = st.ly / 32768, st.lx / 32768
        held |= ({"up"} if ly < -0.6 else {"down"} if ly > 0.6 else set())
        held |= ({"left"} if lx < -0.6 else {"right"} if lx > 0.6 else set())
        for name in sorted(held):
            if name not in self.nav_down:
                self.nav_next[name] = now + 0.4
                self.nav_since[name] = now
            elif name in ("up", "down", "left", "right") and now >= self.nav_next.get(name, now + 1):
                self.nav_next[name] = now + 0.12
            else:
                continue
            self.menu_last = now
            if name == "b" and (menu_page() if getattr(self, "player_no", 1) == 1 else menu_page(self.player_no)) == "main":
                self.nav_down = held
                self.menu_close()
                return True
            message = {"menu": "nav", "button": name}
            long = now - self.nav_since.get(name, now)
            if name in ("left", "right") and long >= 1.5:  # a long slider, end to end
                message["steps"] = 10 if long >= 3 else 5
            self.send_overlay(message)
        self.nav_down = held
        if now - getattr(self, "menu_ping", 0.0) >= 1.0:
            self.menu_ping = now
            if not self.send_overlay({"menu": "ping"}):
                # The overlay is gone (it crashed, or the tray was closed): give the game
                # its controller back now, not after the menu's time-out (or never).
                log.info("the Quick Menu Overlay stopped answering: giving the game its input back")
                self.menu_open = False
                self.apply_lights()
                return False
        close_after = _global("close_after")
        if close_after and now - self.menu_last > close_after:
            self.menu_close()
        return True

    def player_shortcuts(self, st: report.State) -> None:
        """Player is a shift: Player + G1-G4 (profiles, desktop mode) and Player + d-pad
        (headset volume, mic) are Buff's own, and never reach the game."""
        if "PROFILE" not in st.pressed:
            self.shift_down = set()
            return
        for g in SHIFT_KEYS:
            if g in st.pressed and g not in self.shift_down:
                self.shift(g)
        for b, action in AUDIO_KEYS.items():
            if b in st.pressed and b not in self.shift_down:
                self.audio_action(action)
        if "VIEW" in st.pressed and "VIEW" not in self.shift_down:
            self.record_toggle(time.monotonic())
        self.shift_down = {g for g in (*SHIFT_KEYS, *AUDIO_KEYS, "VIEW") if g in st.pressed}
        st.pressed -= set(SHIFT_KEYS) | set(AUDIO_KEYS) | {"G5", "VIEW"}

    # ---- recording a macro from the controller (Player + View) -----------------------
    def record_toggle(self, now: float) -> None:
        rec = getattr(self, "recording", None)
        if rec is None:
            cfg = tuning.load(ACTIVE["path"])
            slot = next((m for m in tuning.MACROS if not cfg.macros.get(m)), tuning.MACROS[-1])
            self.recording = {"slot": slot, "since": now, "held": frozenset(), "steps": []}
            self.apply_lights()
            self.buzz_until = now + 0.15
            log.info("recording macro %s", slot)
            popup(f"Recording macro {slot}: press the buttons, then Player + View to stop")
            return
        self.recording = None
        self.buzz_until = now + 0.3
        self.apply_lights()
        text = recorded_text(rec["steps"])
        if not text:
            popup("Nothing recorded")
            return
        try:
            cfg = tuning.load(ACTIVE["path"])
            cfg.macros[rec["slot"]] = text
            quickmenu.save_settings(cfg, ACTIVE["path"])
        except OSError as e:
            log.warning("couldn't save the macro: %s", e)
            popup("Couldn't save the macro")
            return
        log.info("macro %s recorded: %s", rec["slot"], text)
        popup(f"Saved as macro {rec['slot']}. Put it on a button in Settings → Extra buttons, "
              "or the Quick Menu Overlay's 'Buttons, rumble and light' page")

    def record_step(self, st: report.State, now: float) -> None:
        """While recording: note each change in the buttons held, and how long it lasted."""
        rec = getattr(self, "recording", None)
        if rec is None:
            return
        held = frozenset(b for b in st.pressed if b in RECORDABLE)
        if held != rec["held"]:
            rec["steps"].append((rec["held"], round((now - rec["since"]) * 1000)))
            rec["held"], rec["since"] = held, now

    def cancel_volume(self):
        self.volume_direction = self.volume_pending = None

    def repeat_volume(self, now, mapped=()):
        """The press already sent one step. Repeat only while one direction is held."""
        held = VOLUME_ACTIONS.intersection(mapped)
        held.update(self.OWN_ACTIONS[g] for g in getattr(self, "own_volume", ()))
        held.update(AUDIO_KEYS[k] for k in ("DUP", "DDOWN") if k in getattr(self, "shift_down", ()))
        direction = next(iter(held)) if len(held) == 1 else None
        if direction != getattr(self, "volume_direction", None):
            self.cancel_volume()
            self.volume_direction = direction
            self.volume_next = now + VOLUME_DELAY
        elif direction and now >= self.volume_next and self.volume_pending is None:
            # Never catch up missed intervals in a burst after a slow audio command.
            self.volume_next = now + VOLUME_INTERVAL
            self.audio_action(direction, repeat=True)

    def audio_action(self, action: str, *, repeat=False) -> None:
        """Mic mute and headset volume, off the controller's own thread."""
        def run() -> None:
            if action == "audio:mute":  # the headset's sound, like G4 does by itself
                name = audio.sink(getattr(self, "node", None))
                was = audio.muted("sink", name)
                if was is None:
                    return
                audio.set_muted("sink", name, not was)
                log.info("headset %s", "on" if was else "muted")
                quickmenu.send({"osd": "text", "text": "Headset on" if was else "Headset muted"})
            elif action == "audio:mic":
                if _PTT["on"]:
                    return
                now = audio.toggle_mic()
                if now is not None:
                    _MIC["muted"] = now
                    log.info("mic %s", "muted" if now else "on")
                    self.buzz_until = time.monotonic() + 0.15
                    if not quickmenu.send({"osd": "mic", "muted": now}):
                        status.notify("Buff", "Mic muted" if now else "Mic on")
            else:
                now = audio.nudge_volume(VOLUME_STEP if action == "audio:up" else -VOLUME_STEP)
                if now is not None:
                    log.info("headset volume %d%%", now)
                    self.buzz_until = time.monotonic() + 0.05
                    quickmenu.send({"osd": "volume", "value": now})
        if action in VOLUME_ACTIONS:
            if not repeat:
                audio.volume_jobs(run)
                return
            self.volume_pending = token = object()

            def step():
                if self.volume_pending is token:
                    try:
                        run()
                    finally:
                        if self.volume_pending is token:
                            self.volume_pending = None
            audio.volume_jobs(step)
        else:
            (audio.mic_jobs if action == "audio:mic" else audio.background)(run)

    def apply_audio(self) -> None:
        """On connecting: the sidetone setting, and the headset as the default device if
        the settings ask (remembering what was default, to put it back)."""
        cfg, first = self.cfg, self.sound_lead()
        self.monitor_job = job = object()

        def run() -> None:
            if self.monitor_job is not job or not first:
                return
            apply_mic_filter(cfg)
            if self.monitor_job is not job:
                return  # a newer voice selection is queued
            # through Buff, hear the voice as others do (filtered, changed)
            heard = micfilter.NODE if micfilter.running() else None
            audio.apply_sidetone(cfg.sidetone, cfg.sidetone_via, heard)
            if cfg.switch_audio and first and self.headset_there():
                self.switch_to_headset()
            if cfg.sidetone >= 0:  # the sound system can reset the controller's mixer
                # as it picks the headset up: set it again a little later, in its turn
                def retry():
                    if self.monitor_job is not job or self.cfg is not cfg or not self.sound_lead():
                        return
                    if cfg.sidetone_via in ("buff", "raw") and cfg.sidetone > 0 and audio._soft_input():
                        return
                    audio.apply_sidetone(cfg.sidetone, cfg.sidetone_via, heard)
                again = threading.Timer(3, audio.serial, args=(retry,))
                again.daemon = True
                again.start()
        audio.serial(run)

    def headset_there(self) -> bool:
        """Is a headset plugged into the controller, as far as Buff can tell? A controller
        that reports its jack says so in its first message; until then it isn't taken as
        plugged in (or the sound would jump to the controller and back on every connect).
        One that never reports it is taken as plugged in, as before."""
        plugged = getattr(self, "headset_plugged", None)
        if plugged is None:
            return getattr(self.decoder, "headset_bit", None) is None
        return plugged

    def switch_to_headset(self) -> None:
        """Make the headset and mic the default sound devices, remembering what was
        default to put it back. Runs on the sound jobs' thread."""
        # Settings saves also call apply_audio. Respect a later manual output choice.
        if getattr(self, "audio_before", None) or not self.cfg.switch_audio or not self.headset_there():
            return
        headset, mic = audio.sink(), audio.source()
        out = headset  # (Buff's sound chain, if on, follows it there: follow_sound)
        mic = micfilter.NODE if mic and micfilter.running() else mic
        if not (out or mic):
            return
        self.audio_before = audio.defaults()
        audio.remember(self.audio_before)
        log.info("headset and mic are now the default sound devices")
        audio.set_defaults(out, mic)
        follow_sound()
        if getattr(self, "headset_plugged", None) is False:
            # pulled out while this was switching: undo it
            self.restore_audio()

    def watch_headset(self, data: bytes) -> None:
        """The controller says when a headset goes into its jack or comes out. With
        "use the headset" on, the computer's sound follows: back to the speakers when
        it's pulled out, to the headset again when it's plugged back in."""
        now_in = getattr(self.decoder, "headset_in", lambda d: None)(data)
        before = getattr(self, "headset_plugged", None)
        if now_in is None or now_in == before:
            return
        self.headset_plugged = now_in
        if before is None:  # the first word on it since connecting
            if now_in and self.cfg.switch_audio and self.sound_lead():
                audio.serial(self.switch_to_headset)
            return
        log.info("headset plugged in" if now_in else "headset unplugged")
        if not self.cfg.switch_audio or not self.sound_lead():
            return
        if now_in:
            self.apply_audio()
        else:
            self.restore_audio()

    def restore_audio(self, wait: bool = False) -> None:
        """Put the previous default sound devices back, unless someone changed them."""
        before = getattr(self, "audio_before", None)
        if not before:
            return
        self.audio_before = None
        def run() -> None:
            now_out, now_mic = audio.defaults()
            if now_out == eq.NODE:
                now_out = eq.target() or now_out
            audio.remember((now_out, now_mic))  # something the person picked themselves
            out, mic = audio.to_restore(before)
            audio.set_defaults(out if audio.is_ours(now_out) else None,
                               mic if audio.is_ours(now_mic) else None)
            log.info("default sound devices put back")
            follow_sound()
        audio.serial(run, wait=10 if wait else 0)

    def say(self, message: str) -> None:
        log.info(message)
        self.buzz_until = time.monotonic() + 0.15
        status.notify("Buff", message)

    def read_keys(self) -> None:
        """Software mode's extra-button messages (the gamepad message leaves them out then):
        remember what's held and handle the controller's state again with them."""
        if not self.commands:
            return
        for pkt in self.commands.read_events():
            mask = control.key_mask(pkt)
            if mask is None:
                continue
            keys = control.soft_keys(mask)
            # (bits 0-17 are the ordinary buttons, which the gamepad message has too: seen
            # in a recording of play, A as bit 5, the d-pad, the stick clicks)
            unknown = mask & ~sum(1 << b for b in control.SOFT_KEYS) & ~((1 << 18) - 1)
            if unknown and unknown != getattr(self, "soft_unknown", 0):
                log.info("software mode: unknown key bits %#010x", unknown)
            self.soft_unknown = unknown
            if keys != getattr(self, "soft_pressed", set()):
                self.soft_pressed = keys
                if self.last:
                    self.handle(self.last)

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
            if data[0] == self.decoder.report_id and data != self.last:
                self.last = data
                self.handle(data)

    FIND_FOR = 10.0  # seconds of buzzing and flashing

    def find(self, now: float) -> None:
        """Help someone find the controller: pulse the motors and flash the light (until
        it's done, or a button on it is pressed)."""
        self.find_started = now
        self.finding_until = now + self.FIND_FOR

    def found_by(self, pressed: set, now: float) -> None:
        """A button pressed while it buzzes: it's found, stop. (Not in the first half
        second: that's likely the press that switched it on.)"""
        if pressed and now < getattr(self, "finding_until", 0.0) \
                and now - getattr(self, "find_started", 0.0) > 0.5:
            self.finding_until = now  # find_tick puts its light back as it was

    def find_tick(self, now: float) -> None:
        until = getattr(self, "finding_until", 0.0)
        if not until:
            return
        if now >= until:
            self.finding_until = 0.0
            self.shown_light = None
            self.apply_lights()  # back to its usual light
            return
        on = int((until - now) / 0.25) % 2 == 0
        if not self.commands or on == getattr(self, "find_lit", None):
            return
        self.find_lit = on
        try:
            if not self.soft:
                self.commands.software_mode()
                self.commands.open_lights()
                self.soft = True
            self.commands.write_lights([(255, 255, 255) if on else (0, 0, 0)] * control.LEDS)
            self.shown_light = None
        except (OSError, control.CommandError) as e:
            log.warning("couldn't flash the light: %s", e)

    def react_light(self, level: tuple[int, int], now: float) -> None:
        """The "rumble" light: flares with the motors and fades after, at most 25 times a
        second, and only when the change is big enough to see."""
        hit = max(level[0], level[1] * 0.7) / 255
        react = max(hit, getattr(self, "react", 0.0) * 0.82)  # a quick fade, not a cut
        if react < 0.02:
            react = 0.0
        if now - getattr(self, "react_at", 0.0) < 0.04:
            return
        before = getattr(self, "react", 0.0)
        if abs(react - before) >= 0.04 or (react == 0 and before):
            self.react, self.react_at = react, now
            self.apply_lights()

    def rumble(self, level: tuple[int, int]) -> None:
        now = time.monotonic()
        if now < getattr(self, "finding_until", 0.0):  # full power, with short gaps so
            level = (255, 255) if now % 1.0 < 0.8 else (0, 0)  # it rattles under a cushion
        elif now < self.buzz_until:  # a short buzz confirms a shortcut
            level = (max(level[0], 150), max(level[1], 150))
        if self.cfg.light_mode == "rumble":
            self.react_light(level, now)
        if self.motors:
            try:
                self.motors.set(*level)
            except OSError as e:
                log.warning("rumble write failed: %s", e)
                self.motors = None

    def close(self, wait: bool = True) -> None:
        """Let go of the controller. `wait`: finish the sound clean-up before returning
        (when the driver stops); otherwise it runs in its turn on the sound jobs' thread,
        so the other players' pads never stall while it does.
        Every step runs whatever happened in the one before: first of all, nothing the
        game sees may stay held down (a trigger, a stick, a macro's key)."""
        self.cancel_volume()
        self.monitor_job = None
        Session.OPEN.discard(self)

        def step(what: str, job) -> None:
            try:
                job()
            except (OSError, control.CommandError) as e:  # usual once it's unplugged
                log.debug("couldn't %s: %s", what, e)
            except Exception:  # noqa: BLE001 - the remaining steps matter more
                log.exception("couldn't %s while letting go of the controller", what)
        step("let go of the pad", self.pad.neutral)
        mouse = getattr(self, "mouse", None) or (self.desktop.mouse if self.desktop else None)
        if mouse:  # desktop mode and keyboard-and-mouse mode both click it
            step("let go of the mouse", mouse.release)
        if self.kbd:
            step("let go of the keys", self.kbd.release_all)
        if getattr(self, "link_watch", None):
            step("stop the signal watch", self.link_watch.stop)
        step("release push to talk", self.release_voice)
        step("close the Quick Menu", self.menu_close)
        if getattr(self, "history_on", False):
            step("close history", lambda: self.send_overlay({"history": "off"}))
        step("put the sound back", lambda: self._close_sound(wait))
        if getattr(self, "headset_watch", None):
            step("stop watching the headset", self.headset_watch.stop)
        if getattr(self, "awake_hold", False) and self.commands:  # never left awake for good
            step("put the sleep timer back", lambda: self.release_awake("letting go"))
        if self.motors:
            step("stop the rumble", self.motors.close)
        if self.commands:
            if self.soft:
                step("give the controller its own light back", self.commands.hardware_mode)
            step("close the command channel", self.commands.close)
        if self.hidden:
            step("give back the hidden device", self.hidden.ungrab)
            step("close the hidden device", self.hidden.close)
        step("close the controller", lambda: os.close(self.fd))

    def _close_sound(self, wait: bool = True) -> None:
        if self.sound_lead():
            self.restore_audio()
            def tidy() -> None:
                audio.stop_soft_sidetone()  # nothing to play into once the headset's gone
                if eq.running():
                    eq.stop()
                if micfilter.running():
                    micfilter.stop()
            audio.serial(tidy, wait=10 if wait else 0)
        else:
            self.restore_audio()



MENU_LIGHT = (255, 140, 0)  # amber while the quick menu has the controller

_MENU = {"checked": 0.0, "stamp": None, "button": tuning.AUTO_MENU, "popups": True, "light": True,
         "history": tuning.AUTO_MENU, "close_after": quickmenu.IDLE_CLOSE, "history_rstick": False}


def _global(key: str):
    """A setting that only the all-games settings decide, whatever profile is in use
    (looked at again at most once a second)."""
    now = time.monotonic()
    if now - _MENU["checked"] >= 1.0:
        _MENU["checked"] = now
        stamp = config_stamp(tuning.CONFIG_PATH)
        if stamp != _MENU["stamp"]:
            _MENU["stamp"] = stamp
            c = tuning.load(tuning.CONFIG_PATH)
            _MENU.update(button=c.menu_button, popups=c.popups, light=c.menu_light,
                         history=c.history_button, close_after=c.menu_close,
                         history_rstick=c.history_right_stick)
    return _MENU[key]


TOGGLE_GAP = 0.35  # s: a second press of an overlay's button sooner than this is the same one


def pinned_path(se) -> Path | None:
    """The profile this controller was given for itself (any game), if any."""
    m = getattr(se, "match", None)
    if m is None:
        return None
    pid = pins.controller_pin(f"{m.vendor:04x}:{m.product:04x}", getattr(se, "instance", None))
    if not pid or not profiles.is_id(pid):
        return None
    path = profiles.path_for(pid)
    return path if path.exists() else None


def own_settings(se, cfg: tuning.Config) -> None:
    """Keep a pinned controller on its own profile (and one unpinned on the shared one)."""
    path = pinned_path(se)
    stamp = config_stamp(path) if path else None
    if stamp == getattr(se, "pin_stamp", None):
        return
    se.pin_stamp = stamp
    selected = load_config(path) if path else cfg
    if hasattr(se, "change_config"):
        se.change_config(selected)
    else:
        se.cfg = selected
    log.info("player %d's controller: %s", getattr(se, "player_no", 1),
             f"its own settings ({path.stem})" if path else "the shared settings")
    se.apply_lights()
    se.apply_sleep()
    if hasattr(se, "apply_audio"):
        se.apply_audio()


def configure_slot(sl: Slot, cfg: tuning.Config) -> None:
    if sl.session:
        own_settings(sl.session, cfg)
    tune_mixer(sl.mixer, getattr(sl.session, "cfg", cfg))


def menu_button() -> str:
    return _global("button")


ACTIVE = {"path": tuning.CONFIG_PATH}  # the settings in use, where a recorded macro goes
RECORDABLE = {"A", "B", "X", "Y", "LB", "RB", "MENU", "LS", "RS", "DUP", "DDOWN", "DLEFT",
              "DRIGHT"}


HISTORY_ORDER = ["L↑", "L↗", "L→", "L↘", "L↓", "L↙", "L←", "L↖",
                 "R↑", "R↗", "R→", "R↘", "R↓", "R↙", "R←", "R↖", "↑", "↓", "←", "→",
                 "A", "B", "X", "Y", "LB", "RB", "LT", "RT", "LS", "RS", "View", "Menu",
                 "P1", "P2", "P3", "P4", "S1", "S2", "G1", "G2", "G3", "G4", "G5"]
HISTORY_NAMES = {"DUP": "↑", "DDOWN": "↓", "DLEFT": "←", "DRIGHT": "→", "VIEW": "View",
                 "MENU": "Menu", "PADDLE_L1": "P1", "PADDLE_L2": "P2", "PADDLE_R1": "P3",
                 "PADDLE_R2": "P4", "SAX_L": "S1", "SAX_R": "S2"}
STICK_ARROWS = {(0, -1): "L↑", (1, -1): "L↗", (1, 0): "L→", (1, 1): "L↘", (0, 1): "L↓",
                (-1, 1): "L↙", (-1, 0): "L←", (-1, -1): "L↖"}


def stick_arrow(x: int, y: int) -> str | None:
    """A stick's direction, 8 ways, once pushed past 60%; None nearer the middle."""
    fx, fy = x / 32768, y / 32768
    if fx * fx + fy * fy <= 0.36:
        return None
    import math
    step = round(math.atan2(fy, fx) / (math.pi / 4)) % 8  # 0 = right, then clockwise (y is down)
    return STICK_ARROWS[[(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1),
                         (1, -1)][step]]


def input_labels(st: report.State, right_stick: bool = False) -> frozenset[str]:
    """What the player is pressing, as short names: buttons, triggers pulled past half way,
    and the left stick's direction (8 ways, past 60%); the right stick's too if asked."""
    out = {HISTORY_NAMES.get(b, b) for b in st.pressed if b != "PROFILE"}
    if st.lt > 512:
        out.add("LT")
    if st.rt > 512:
        out.add("RT")
    left = stick_arrow(st.lx, st.ly)
    if left:
        out.add(left)
    right = stick_arrow(st.rx, st.ry) if right_stick else None
    if right:
        out.add("R" + right[1:])
    return frozenset(o for o in out if o in HISTORY_ORDER)


def ordered(labels) -> list[str]:
    return sorted(labels, key=HISTORY_ORDER.index)


def recorded_text(steps: list[tuple[frozenset, int]]) -> str:
    """Recorded steps as a macro: 'A 80, wait 120, B+X 60'. The wait before the first press
    and after the last are dropped; each step is kept within 10 ms to 5 s."""
    while steps and not steps[0][0]:
        steps = steps[1:]
    while steps and not steps[-1][0]:
        steps = steps[:-1]
    parts = []
    for held, ms in steps[:40]:
        name = "+".join(sorted(held)) if held else "wait"
        parts.append(f"{name} {max(10, min(5000, ms))}")
    return ", ".join(parts)


_PTT = {"on": False, "talking": False}  # Buff holds the mic muted for push to talk
_MIC = {"muted": False, "checked": 0.0}  # the mic's mute, looked at every few seconds


_talkers: set = set()
_original_mutes: dict[str, bool] = {}  # only accessed on the mic worker


def _sync_mic(wait: float = 0) -> None:
    def run():
        # Read current intent on the worker so a queued press cannot outlive release.
        if not _PTT["on"]:
            for name, muted in _original_mutes.items():
                audio.set_muted("source", name, muted)
            _original_mutes.clear()
            return
        name = audio.source()
        if not name:
            return
        if name not in _original_mutes:
            # If the prior state is unknown, leave it muted on exit.
            _original_mutes[name] = audio.muted("source", name) is not False
        audio.set_muted("source", name, not _PTT["talking"])
    audio.mic_jobs(run, wait=wait)


def push_to_talk(talking: bool, owner=None) -> None:
    if talking:
        _talkers.add(owner)
    else:
        _talkers.discard(owner)
    talking = bool(_talkers)
    if _PTT["talking"] == talking:
        return
    _PTT["talking"] = talking
    _sync_mic()
    if _global("popups"):
        quickmenu.send({"osd": "mic", "muted": not talking, "ptt": True})


def apply_ptt(*configs: tuning.Config, force=False, wait=0) -> None:
    want = any(tuning.uses_ptt(c) for c in configs)
    if want == _PTT["on"] and not (force and want):
        return
    _PTT["on"] = want
    if not want:
        _talkers.clear()
        _PTT["talking"] = False
    _sync_mic(wait)


def ptt_on_connect(*configs: tuning.Config) -> None:
    apply_ptt(*configs, force=True)


def menu_page(player=1) -> str:
    """Which page of the quick menu is showing: B goes back from the others."""
    try:
        return quickmenu.page_path(player).read_text().strip() or "main"
    except OSError:
        return "main"


def popup(text: str) -> bool:
    """Show a line over the game (if pop-ups are on and the overlay is running)."""
    return bool(_global("popups")) and quickmenu.send({"osd": "text", "text": text})


NUDGE_BELOW = 25  # % : after a game, remind to charge below this


def charge_nudge(sessions: list) -> None:
    """A game just closed: if a controller is low and not charging, remind to plug it in."""
    for se in sessions:
        if se.battery is None or se.kind == "wired" or se.charge in (status.CHARGING, status.FULL):
            continue
        if se.battery < NUDGE_BELOW:
            who = (f"Player {getattr(se, 'player_no', 1)}'s controller"
                   if getattr(se, "many", False) else "Your controller")
            log.info("game closed with the battery at %d%%: reminding to charge", se.battery)
            status.notify("Buff: time to charge",
                          f"{who} is at {se.battery}%. Plug it in now so it's ready next time.")


DROPOUTS: list[float] = []   # when the wireless link dropped mid-use
DROPOUT_WINDOW = 30 * 60
DROPOUT_WARN = 3
_DROPOUT_TOLD = {"at": None}


def dropout(now: float) -> None:
    """Count wireless dropouts; after several in half an hour, say what usually fixes it
    (at most once an hour)."""
    DROPOUTS.append(now)
    DROPOUTS[:] = [t for t in DROPOUTS if now - t <= DROPOUT_WINDOW]
    told = _DROPOUT_TOLD["at"]
    log.info("wireless dropout (%d in the last 30 minutes)", len(DROPOUTS))
    if len(DROPOUTS) >= DROPOUT_WARN and (told is None or now - told > 3600):
        _DROPOUT_TOLD["at"] = now
        msg = (f"The wireless connection dropped {len(DROPOUTS)} times in the last 30 minutes. "
               "Plugging the receiver into a USB extension cable and putting it in plain view "
               "of where you sit usually fixes this; USB 3 ports and Wi-Fi routers nearby can "
               "interfere too.")
        status.notify("Buff: wireless keeps dropping", msg)
        popup("Wireless keeps dropping: see the notification for a fix")


_TROUBLE: dict = {"told": False}


def trouble(where: str, now: float | None = None) -> None:
    """Something went wrong that Buff didn't expect (a bug). Log it, at most once a minute
    for each place so the log stays readable, tell the person once, and carry on: the
    driver stopping would leave games with no controller at all."""
    now = time.monotonic() if now is None else now
    if now - _TROUBLE.get(where, -1e9) >= 60:
        _TROUBLE[where] = now
        log.exception("unexpected problem in the %s; Buff carries on", where)
        import traceback
        from buff import diagnose
        diagnose.note_problem(where, traceback.format_exc())
    if not _TROUBLE["told"]:
        _TROUBLE["told"] = True
        status.notify("Buff hit a problem",
                      "Buff kept running, but something didn't work as it should. Please make "
                      "a report: Buff app, Help and reports.")


def battery_badge(level: int | None) -> None:
    """The small low-battery mark in the corner; None takes it away."""
    if _global("popups") or level is None:
        quickmenu.send({"osd": "battery", "level": level})


_LEVELS: dict = {"key": None}


def apply_levels(cfg: tuning.Config, path: Path, force: bool = False) -> None:
    """Set the headset volume and mic level these settings keep (a game's own), when they
    come into use or change; not on every reload, so the volume buttons still work."""
    key = (str(path), cfg.volume, cfg.mic_level)
    if key == _LEVELS["key"] and not force:
        return
    _LEVELS["key"] = key
    if cfg.volume < 0 and cfg.mic_level < 0:
        return
    def run() -> None:
        if cfg.volume >= 0 and audio.sink():
            audio.set_volume("sink", audio.sink(), cfg.volume)
        if cfg.mic_level >= 0 and audio.source():
            audio.set_volume("source", audio.source(), cfg.mic_level)
        log.info("headset volume %s, mic level %s for these settings",
                 cfg.volume if cfg.volume >= 0 else "unchanged",
                 cfg.mic_level if cfg.mic_level >= 0 else "unchanged")
    audio.background(run)


SOUND: dict = {"cfg": None, "gains": None}  # the settings Buff's sound chain follows


def wanted_output(default: str | None, target: str | None, present: list[str]) -> str | None:
    """Where Buff's sound should go: the output just picked (by the person, or by Buff for
    the controller's headset), else where it goes now, else the one to fall back on."""
    if default and default in present:
        return default
    if target and target in present:
        return target
    fallback = audio.to_restore((None, None))[0]
    return fallback if fallback in present else (present[0] if present else None)


def follow_sound(cfg: tuning.Config | None = None) -> None:
    """Keep Buff's sound chain (equalizer, virtual surround, night mode) on whatever
    output is in use, carried over when the person picks another or a headset goes into
    the controller or comes out; started and stopped as the settings ask. Runs on the
    sound jobs' thread, every couple of seconds."""
    cfg = cfg or SOUND["cfg"]
    if cfg is None:
        return
    night = cfg.night and eq.plugin(eq.COMPRESSOR) is not None
    gains = list(cfg.eq_bands if cfg.eq else [0.0] * len(eq.BANDS))
    running = eq.running()
    if not (cfg.eq or cfg.surround or night):
        if running:
            current = audio.defaults()[0]
            back = wanted_output(current, eq.target(), audio.outputs())
            if current == eq.NODE:
                audio.set_defaults(back, None)
            audio.move_streams(eq.NODE, back)
            eq.stop()
            log.info("sound chain off: sound goes straight to %s", back)
        return
    present = audio.outputs()
    default = audio.defaults()[0]
    target = eq.target() if running else None
    want = wanted_output(default, target, present)
    if not want:
        return

    def bypass():
        current = audio.defaults()[0]
        if current == eq.NODE:
            audio.set_defaults(want, None)
        audio.move_streams(eq.NODE, current if current in present else want)

    restart = not (running and eq.current(cfg.surround, night) and (target or eq.node_id() is not None))
    if not restart and target != want:
        restart = not eq.retarget(want)
        if not restart:
            log.info("Buff's sound now goes to %s", want)
    if restart:
        if running:
            bypass()
        started = eq.start(gains, want, cfg.surround, night)
        for _ in range(20 if started else 0):
            if eq.node_id() is not None and eq.target() == want:
                break
            time.sleep(0.15)
        else:
            bypass()
            log.warning("sound effects unavailable, keeping playback on the physical output")
            return
        SOUND["gains"] = gains
        log.info("sound chain on for %s (equalizer %s, surround %s, night mode %s)", want,
                 "on" if cfg.eq else "off", "on" if cfg.surround else "off",
                 "on" if night else "off")
    elif gains != SOUND["gains"]:
        eq.set_live(gains)
        SOUND["gains"] = gains
    # Keep the tray's chosen default. Route playback through the filter per stream.
    # A new stream wakes SoundWatch. Moving it must not trigger another pass.
    current = audio.defaults()[0]
    if current == want:
        audio.move_streams(want, eq.NODE)
    elif current != eq.NODE:
        return  # the selection changed while the filter was starting
    audio.remember((want, None))  # (not the controller's headset: what to put back)


REPAIR = soundfix.Repair()


def tell(message: str) -> None:
    """On screen over the game, or as a notification without the overlay."""
    if not popup(message):
        status.notify("Buff", message)


def wants_mic(cfg: tuning.Config) -> bool:
    """Are any of Buff's mic features on?"""
    return bool(cfg.noise_filter and micfilter.available() or cfg.chat_mic
                or cfg.voice != "off" and micfilter.voices_available()
                or cfg.sidetone > 0 and cfg.sidetone_via in ("buff", "raw"))


def recover_sound(session, job) -> None:
    """Bring back a headset the sound system lost, then what Buff runs on its mic."""
    if not job or session.monitor_job is not job or not session.sound_lead():
        return
    if session.headset_there():
        if REPAIR.check(wants_mic(session.cfg), tell):
            follow_sound()
    recover_mic(session, job)


def fix_sound(session) -> None:
    """The Quick Menu's Fix my sound. Runs on the sound jobs' thread."""
    if not session or not session.headset_there():
        tell("Plug your headset into the controller first" if session else "Turn the controller on first")
        return
    log.info("fixing the sound, as asked")
    before = audio.defaults()
    cfg = session.cfg

    def rebuild() -> None:
        apply_mic_filter(cfg, repair=True)
        audio.apply_sidetone(cfg.sidetone, cfg.sidetone_via, micfilter.NODE if micfilter.running() else None)
    worked, message = soundfix.fix(rebuild)
    if worked:
        REPAIR.reset()
        if not getattr(session, "audio_before", None):
            session.audio_before = before  # to put back when the headset or controller goes
            audio.remember(before)
        follow_sound()
        apply_levels(cfg, ACTIVE.get("path") or tuning.CONFIG_PATH, force=True)  # a volume they keep
    log.info("fix my sound: %s", message)
    tell(message)


def recover_mic(session, job):
    """Repair a lost mic chain after a sound server restart. Leave output selection alone."""
    if not job or session.monitor_job is not job or not session.sound_lead():
        return
    cfg = session.cfg
    effects = (cfg.noise_filter and micfilter.available() or
               cfg.voice != "off" and micfilter.voices_available() or cfg.chat_mic)
    monitor = cfg.sidetone > 0 and cfg.sidetone_via in ("buff", "raw")
    if not (effects or monitor) or not audio.source():
        return
    missing = effects and (not micfilter.running() or micfilter.NODE not in audio._names("sources")
                           or not micfilter.mixer_ready())
    if effects and not missing and not micfilter.connected(audio.source()):
        time.sleep(1)  # (it may only now be connecting)
        mic = audio.source()
        missing = bool(mic) and not micfilter.connected(mic)
        if missing:
            log.warning("Buff Mic had lost the headset's mic: connecting it again")
    if session.monitor_job is not job:
        return
    if missing:
        apply_mic_filter(cfg, repair=True)
    if monitor and (missing or not audio._soft_input()) and session.monitor_job is job:
        audio.apply_sidetone(cfg.sidetone, cfg.sidetone_via, micfilter.NODE if micfilter.running() else None)


def apply_mic_filter(cfg: tuning.Config, repair=False) -> None:
    """Start or stop the mic's chain (noise filter, voice changer), moving what records the
    mic onto it (or back)."""
    mic = audio.source()
    noise = cfg.noise_filter and micfilter.available()
    voice = cfg.voice if micfilter.voices_available() else "off"
    if (noise or voice != "off" or cfg.chat_mic) and mic:
        monitor = cfg.sidetone_via == "buff" and cfg.sidetone > 0
        if repair or not (micfilter.running() and micfilter.current(noise, voice, cfg.voice_pitch, monitor, cfg.mic_sensitivity)):
            if not micfilter.start(mic, noise, voice, cfg.voice_pitch, monitor, cfg.mic_sensitivity):
                log.warning("could not start the microphone effects")
                return
            for _ in range(20):
                if micfilter.NODE in (audio._run("pactl", "list", "sources", "short") or ""):
                    break
                time.sleep(0.15)
            log.info("mic chain on: noise filter %s, voice %s", "on" if noise else "off", voice)
        audio.switch_mic(mic, micfilter.NODE)
    elif micfilter.running():
        audio.switch_mic(micfilter.NODE, mic)
        micfilter.stop()
        log.info("mic chain off")


STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "buff"
SLEEP_RESTORE = STATE / "sleep-before-off.json"  # the real timer while a switch-off is pending
ANY_CONTROLLER = ""  # an older Buff's file, which didn't say whose timer it was
OFF_TIMER_MS = 5000  # the controller switches off this long after it's put down
OFF_WAIT = 30.0  # still on after this: it was picked up again; put the timer back


def saved_timers() -> dict[str, dict]:
    """The real sleep timers of controllers being switched off: whose -> {"on", "ms"}."""
    from buff.files import read_json
    if not SLEEP_RESTORE.exists():
        return {}
    data = read_json(SLEEP_RESTORE)
    if not data or "on" in data:  # an older Buff's, or damaged
        return {ANY_CONTROLLER: data}
    return {k: v for k, v in data.items() if isinstance(v, dict)}


def save_timers(timers: dict[str, dict]) -> None:
    if not timers:
        SLEEP_RESTORE.unlink(missing_ok=True)
        return
    SLEEP_RESTORE.parent.mkdir(parents=True, exist_ok=True)
    tuning.write_file(SLEEP_RESTORE, json.dumps(timers))


TICK = 0.02  # seconds between the main loop's background checks
IDLE_WAIT = 0.5  # seconds between looks round the loop with no controller connected

_CLOCKS = {"gap": None}


def woke_up() -> bool:
    """True once after the computer resumes from sleep: the clock that counts sleep moves
    ahead of the one that doesn't."""
    try:
        gap = time.clock_gettime(time.CLOCK_BOOTTIME) - time.clock_gettime(time.CLOCK_MONOTONIC)
    except (AttributeError, OSError):
        return False
    before, _CLOCKS["gap"] = _CLOCKS["gap"], gap
    return before is not None and gap - before > 2.0


def running_game() -> str | None:
    """The running game's profile id, or None; a surprise (a damaged profile, an odd
    process) means "no game" rather than stopping the driver."""
    try:
        return profiles.running_appid()
    except Exception:  # noqa: BLE001
        trouble("game check")
        return None


def light_hex(frame) -> str | None:
    """The colour on show (all the lights share the first one), as #rrggbb, for the app."""
    return "#%02x%02x%02x" % tuple(frame[0]) if frame else None


PLAYER_ORDER = Path(RUNTIME) / "buff-player-order.json"


def assign_player(slots, source, request, keys, mouse, cfg, held):
    """Move physical sessions while games keep their existing pad and rumble handles."""
    target, expected, other = request
    a, b = slots[source], slots.get(target)
    if (not a.session or not expected or a.binding != expected or source == target
            or not 1 <= target <= MAX_PLAYERS or other != (b.binding if b else None)):
        return False
    if b is None:
        mixer = Mixer()
        b = slots[target] = Slot(target, make_pad(target, mixer, {}, held), mixer)
    for slot in (a, b):
        se = slot.session
        if se:
            if getattr(se, "menu_open", False):
                se.menu_close()
                se.wait_confirm_release = True
            if getattr(se, "history_on", False):
                se.toggle_history()
            se.change_config(se.cfg)
            if se.mouse:
                se.mouse.release()
            if se.kbd:
                se.kbd.release_all()
        slot.pad.neutral()
        slot.mixer.stop_all()
        slot.rumbling = False
    a.session, b.session = b.session, a.session
    for slot in (a, b):
        se, n = slot.session, slot.player
        slot.binding = secrets.token_hex(8) if se else None
        slot.gone_at = None  # keep even a vacated player available to the running game
        if se:
            se.player_no, se.pad, se.kbd = n, slot.pad, keys.view(n)
            if isinstance(mouse, extras.VirtualMouse):
                se.mouse = mouse.view(n)
            if se.desktop:
                se.desktop = extras.Desktop(se.mouse)
        set_desktop(n, bool(se and se.desktop))
        tune_mixer(slot.mixer, se.cfg if se else cfg)
    for slot in (a, b):
        if slot.session:
            slot.session.apply_lights()
    return True


def remember_players(players):
    """Keep the player labels in discovery order on a driver restart."""
    try:
        order = [None] * MAX_PLAYERS
        for c in players:
            order[c["player"] - 1] = c.get("instance") or c["ids"]  # (two can be one model)
        tuning.write_file(PLAYER_ORDER, json.dumps(order))
    except OSError:
        log.debug("couldn't save player order", exc_info=True)


def readable(fds, wait):
    """Linux select cannot handle descriptor numbers above 1023."""
    if max(fds, default=0) < 1024:
        return select.select(fds, [], [], wait)[0]
    watcher = select.poll()
    for fd in fds:
        watcher.register(fd, select.POLLIN)
    return [fd for fd, _ in watcher.poll(round(wait * 1000))]


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    log.addHandler(LogToCapture())
    from buff import programs
    if not programs.only_one("driver"):
        # Two drivers would fight over the controller and make two virtual pads. Failing
        # (not a clean exit) lets systemd try again, and take over once the other stops.
        log.error("another Buff driver is already running (the service, or one started by "
                  "hand): stop it first, e.g. systemctl --user stop buff")
        return 1
    stopping = []
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopping.append(True))
    mixer = Mixer()
    audio.background(audio.stop_soft_sidetone)  # a leftover from a crash
    if not sdnotify.stored_fds():  # a restart already has its pad
        wait_for_login(stopping)
        if stopping:
            return 0
    try:
        pad, kbd, mouse, held = make_devices(mixer)
    except Exception as e:  # noqa: BLE001 - say what to do instead of a traceback
        log.error("can't create the virtual Xbox pad (%s). This account needs write access "
                  "to /dev/uinput: run install.sh, then log out and back in. If /dev/uinput "
                  "doesn't exist, load the module with:  sudo modprobe uinput", e)
        return 1
    missing = audio.missing_tools()
    for name, why in missing.items():
        log.warning("%s isn't installed: %s won't work until it is", name, why)
    if "pactl" in missing:
        status.notify("Buff: a sound tool is missing",
                      "pactl isn't installed, so Buff can't change the headset's volume, mic "
                      "or sound devices. Install your distro's pactl package (pulseaudio-utils, "
                      "or libpulse on Arch) and restart Buff.")
    keys = SharedKeys(kbd)
    slots: dict[int, Slot] = {1: Slot(1, pad, mixer)}
    kept = sdnotify.stored_fds() if held else {}
    from buff.files import read_json
    prior = read_json(PLAYER_ORDER, list) if kept else []
    priority: dict[str, int] = {}
    for i, who in enumerate(prior):  # (twice the same, with no serials: the first counts)
        if isinstance(who, str):
            priority.setdefault(who, i)

    def rank(m) -> int:
        model = pins.ident(m.vendor, m.product)
        return priority.get(pins.controller_key(m.node, model) or model,
                            priority.get(model, MAX_PLAYERS))
    for n in range(2, MAX_PLAYERS + 1):  # players 2-4 kept across a restart
        if fd_name(n) in kept:
            m = Mixer()
            slots[n] = Slot(n, make_pad(n, m, kept, True), m)
            slots[n].gone_at = time.monotonic()
    appid = running_game()
    try:
        path = chosen_path(appid)
    except Exception:  # noqa: BLE001 - start anyway, on the normal settings
        trouble("picking the settings", time.monotonic())
        path = tuning.CONFIG_PATH
    ACTIVE["path"] = path
    cfg = load_config(path)
    shown: dict = {}
    next_note = 0.0
    stamp = config_stamp(path)
    next_game = 0.0
    for sl in slots.values():
        tune_mixer(sl.mixer, cfg)
    next_look = 0.0
    next_remember = 0.0
    next_sound = sound_soon = next_repair = 0.0
    sound_watch = audio.SoundWatch()
    sound_watch.start()
    next_check = 0.0
    next_find = next_fix = 0.0
    status.FIX_SOUND_PATH.unlink(missing_ok=True)  # asked while no driver ran: too late now
    waiting_said = False
    denied = 0
    announced: set[tuple] = set()
    appeared: dict[str, float] = {}  # newcomers waiting to see if they're player 1 switching
    strangers: list = []
    next_tick = 0.0

    def sessions() -> list[Session]:
        return [sl.session for sl in slots.values() if sl.session]

    def effective_configs():
        return [getattr(se, "cfg", cfg) for se in sessions()]

    last_slots = {}
    sound = {"lead": None}

    def hand_over_sound(joining=None) -> None:
        """One controller's headset is the computer's: the lowest player's. When that becomes
        another controller, the one before lets go of the sound and the new one takes it."""
        here = sessions()
        lead = min(here, key=lambda se: getattr(se, "player_no", 1), default=None)
        before, sound["lead"] = sound["lead"], lead
        if lead is before:
            return
        audio.lead_node = lead.node if lead else None
        if before in here:
            before.restore_audio()
        if lead and lead is not joining:
            lead.apply_audio()

    def drop(sl: Slot, now: float) -> None:
        if getattr(sl.session, "instance", None):
            last_slots[sl.session.instance] = sl.player
        log.info("player %d's controller disconnected", sl.player)
        try:  # for finding it: where it was last, and whether it was going flat
            gone = sl.session
            model = pins.ident(gone.match.vendor, gone.match.product)
            status.note_last_seen(getattr(gone, "instance", None) or model, {
                "name": gone.match.name, "battery": gone.battery, "player": sl.player,
                "connection": gone.kind})
        except Exception:  # never in the way of letting it go
            log.debug("couldn't note when it was last seen", exc_info=True)
        if sl.session.kind == "wireless" and now - sl.session.last_input < 5:
            dropout(now)  # it was in use a moment ago: the link dropped, it wasn't switched off
        sl.binding = None
        se, sl.session = sl.session, None  # forgotten whatever the clean-up does
        try:
            se.close(wait=False)
        finally:
            sl.mixer.stop_all()
            apply_ptt(*effective_configs())
        if sl.player > 1:
            sl.gone_at = now
        else:
            battery_badge(None)

    sdnotify.notify("READY=1")
    try:
        while not stopping:
            # Set before any stage that can fail, so every later stage always has it. (The
            # others they read, path, appid, strangers, shown, are all set before the loop.)
            now = time.monotonic()
            # The background work (settings, devices, battery, the status note) runs at
            # most 50 times a second: the controller repeats its state about 1000 times a
            # second, and doing it all on every one of those was most of the driver's CPU.
            if now >= next_tick:
                next_tick = now + TICK
                try:
                    disk_stamp = config_stamp(path)
                    if now >= next_game or not disk_stamp[1]:  # profile game started/quit/deleted?
                        next_game = now + 2
                        was, appid = appid, running_game()
                        if was and not appid:
                            charge_nudge(sessions())
                        if chosen_path(appid) != path:
                            path = chosen_path(appid)
                            ACTIVE["path"] = path
                            stamp = None
                            if path == tuning.CONFIG_PATH:
                                log.info("back to the normal settings")
                                popup("Using the all-games settings")
                            else:
                                name = profiles.profiles().get(path.stem, f"game {appid}")
                                log.info("%s started: using its profile", name)
                                popup(f"Using your {name} settings")
                    # Reuse the file check above to notice Quick Menu saves on the next tick.
                    if now >= next_check or disk_stamp != stamp:
                        next_check = now + 1
                        was = CAPTURE.active
                        CAPTURE.check()
                        if CAPTURE.active and not was:
                            log.info("recording for a problem report (settings %s, %d controller(s))",
                                     path.name, len(sessions()))
                        if disk_stamp != stamp:
                            stamp = config_stamp(path)
                            cfg = load_config(path)
                            for se in sessions():
                                if getattr(se, "pin_stamp", None) is not None:
                                    continue  # it has its own settings (see own_settings)
                                se.change_config(cfg)
                                se.apply_audio()
                                se.check_eco()
                                se.apply_sleep()
                                se.apply_lights()
                                if not cfg.switch_audio:
                                    se.restore_audio()
                            apply_levels(cfg, path)
                            log.info("settings reloaded")
                        for sl in slots.values():
                            configure_slot(sl, cfg)
                        apply_ptt(*effective_configs())
                    if now >= next_sound or (sound_watch.changed.is_set() and now >= sound_soon):
                        # Buff's sound chain on the output in use: as soon as the sound
                        # system says something changed, else now and then to be sure
                        sound_watch.changed.clear()
                        next_sound = now + (30 if sound_watch.alive else 2)
                        SOUND["cfg"] = cfg
                        audio.serial(follow_sound)
                    elif not sound_watch.changed.is_set():
                        sound_soon = now + 0.3  # (several changes at once: one look)
                    if now >= next_remember:  # the speakers and mic the person uses without the headset
                        next_remember = now + 15
                        audio.background(lambda: audio.remember(audio.defaults()))
                    if sound_watch.devices.is_set():  # a mic or output came or went: look soon
                        sound_watch.devices.clear()
                        next_repair = min(next_repair, now + 1.5)
                    if now >= next_repair:
                        next_repair = now + 15
                        for se in sessions():
                            if se.sound_lead():
                                audio.serial(lambda s=se, job=getattr(se, "monitor_job", None): recover_sound(s, job))
                    if now >= next_fix:
                        next_fix = now + 0.5
                        if status.FIX_SOUND_PATH.exists():
                            status.FIX_SOUND_PATH.unlink(missing_ok=True)
                            lead = min(sessions(), key=lambda se: getattr(se, "player_no", 1), default=None)
                            audio.serial(lambda s=lead: fix_sound(s))
                    if now >= next_look:  # a controller switched on or plugged in?
                        next_look = now + 1
                        open_nodes = {se.node for se in sessions()}
                        found = device.controllers()
                        coming = [m for m in found if m.decoder and m.node not in open_nodes]
                        if priority:
                            coming.sort(key=rank)
                        new = [m.node for m in coming]
                        for node in list(appeared):
                            if node not in new:
                                del appeared[node]
                        strangers = [m for m in found if m.decoder is None]
                        for m in strangers:  # say once per controller; never take it over
                            key = (m.vendor, m.product, m.how)
                            if key not in announced:
                                announced.add(key)
                                log.warning("%s (%04x:%04x) left as Linux sees it: %s", m.name,
                                            m.vendor, m.product, m.reason)
                                status.notify("Buff: new controller",
                                              f"{m.name}: {m.reason}. It works as Linux sees it. To "
                                              "use it with Buff, open Buff → Tools → Check the "
                                              "button layout.")
                        if not new and not open_nodes and not waiting_said:
                            log.info("controller off or asleep; waiting")
                            waiting_said = True
                        for node in new:
                            free = [n for n in range(1, MAX_PLAYERS + 1)
                                    if n not in slots or slots[n].session is None]
                            if not free:
                                log.warning("more than %d controllers: %s is left alone", MAX_PLAYERS, node)
                                continue
                            n = free[0]
                            match = next(m for m in found if m.node == node)
                            model = pins.ident(match.vendor, match.product)
                            instance = pins.controller_key(node, model)
                            if rank(match) + 1 in free:
                                n = rank(match) + 1
                            if instance and last_slots.get(instance) in free:
                                n = last_slots[instance]
                            # (Not a SCUF switched off by Switch off: it still has the few-second
                            # timer that did it, so it goes off again unless that's put back now.)
                            off_pending = bool({instance or model, ANY_CONTROLLER} & set(saved_timers()))
                            if n > 1 and not off_pending and now - appeared.setdefault(node, now) < JOIN_WAIT:
                                continue  # maybe player 1 switching connection: wait for it to go
                            try:  # the pad is made only once the controller opens, never in vain
                                se = Session(node, slots[n].pad if n in slots else None, cfg,
                                             keys.view(n), mouse, others=bool(open_nodes))
                            except PermissionError as e:
                                # Normal for a second after the controller appears, while the
                                # permission rule is applied; only worth a word if it lasts.
                                denied += 1
                                if denied == 5:
                                    log.warning("still can't open %s (%s): is the permission rule "
                                                "installed? Run install.sh, or see the README", node, e)
                                continue
                            except (ImportError, OSError, ValueError) as e:
                                log.warning("couldn't open %s: %s", node, e)
                                next_look = now + 2
                                continue
                            if n not in slots:
                                m = Mixer()
                                tune_mixer(m, cfg)
                                slots[n] = Slot(n, make_pad(n, m, {}, held), m)
                                se.pad = slots[n].pad
                            sl = slots[n]
                            appeared.pop(node, None)
                            sl.binding = secrets.token_hex(8)
                            se.instance = instance
                            se.player_no = n
                            if isinstance(mouse, extras.VirtualMouse):
                                se.mouse = mouse.view(n)
                            sl.session, sl.gone_at = se, None
                            configure_slot(sl, cfg)
                            ptt_on_connect(*effective_configs())
                            open_nodes.add(node)
                            waiting_said = False
                            denied = 0
                            log.info("player %d's controller connected: %s%s, %s (%s)%s%s", n,
                                     se.match.name, f" (firmware {se.firmware})" if se.firmware else "",
                                     se.kind, node,
                                     " with a learned layout" if se.match.how == "learned" else "",
                                     "" if se.hidden else (" - its own gamepad is kept private by Buff's rule"
                                                           if getattr(se, "private", False)
                                                           else " - its own gamepad is NOT hidden"))
                            se.apply_sleep()  # first: a pending Switch off's short timer goes
                            se.check_eco()
                            se.apply_lights()
                            hand_over_sound(joining=se)
                            se.apply_audio()
                            if status.wanted_now(model, instance):  # "buzz it when it's switched on"
                                status.found_it(se.match.name)
                                se.find(now)
                                log.info("player %d's controller was switched on while being "
                                         "looked for: buzzing and flashing it", n)
                            if n == 1:
                                apply_levels(cfg, path, force=True)
                            popup((f"Player {n}'s controller" if n > 1 or len(sessions()) > 1
                                   else "Controller") + f" connected ({se.kind})")
                            if n in desktop_players() and se.mouse:  # kept across a driver restart
                                se.desktop = extras.Desktop(se.mouse)
                                log.info("player %d: desktop mode still on", n)
                    for n in [n for n, sl in slots.items()  # players 2-4 gone for good: unplug pad
                              if n > 1 and sl.session is None and sl.gone_at is not None
                              and now - sl.gone_at > GONE_GRACE]:
                        sl = slots.pop(n)
                        sdnotify.remove_fd(fd_name(n))
                        sl.pad.close()
                        try:
                            os.remove(effects_path(n))
                        except OSError:
                            pass
                    many = len(sessions()) > 1
                    if now >= next_find and status.FIND_PATH.exists():  # the app's or menu's "find"
                        try:
                            which = status.FIND_PATH.read_text().strip()
                        except OSError:
                            which = "all"
                        status.FIND_PATH.unlink(missing_ok=True)
                        lost = [se for se in sessions()  # (others: not the one in someone's hand)
                                if which != "others" or not getattr(se, "menu_open", False)]
                        for se in lost:
                            se.find(now)
                        log.info("finding %s: buzzing and flashing",
                                 ", ".join(f"player {getattr(se, 'player_no', 1)}'s controller"
                                           for se in lost) or "no controller")
                    if now >= next_find and status.POWER_OFF_PATH.exists():  # the app's Switch off
                        status.POWER_OFF_PATH.unlink(missing_ok=True)
                        if not [se for se in sessions() if se.power_off(now)]:
                            log.info("asked to switch off, but no wireless controller is connected")
                    if now >= next_find:
                        for n in list(slots):
                            request = status.take_assignment(n)
                            if request and assign_player(slots, n, request, keys, mouse, cfg, held):
                                next_note = 0.0
                                priority.clear()
                                popup(f"Controller moved from Player {n} to Player {request[0]}")
                        for n, slot in slots.items():
                            request = status.desktop_request(n)
                            if request.exists():
                                request.unlink(missing_ok=True)
                                if slot.session:
                                    slot.session.toggle_desktop()
                    if now >= next_find and status.DESKTOP_ASK_PATH.exists():  # menu, app or tray
                        status.DESKTOP_ASK_PATH.unlink(missing_ok=True)
                        if sessions():
                            min(sessions(), key=lambda se: getattr(se, "player_no", 1)).toggle_desktop()
                    if now >= next_find:
                        next_find = now + 0.5
                    hand_over_sound()
                    resumed = woke_up()
                    if resumed:
                        log.info("the computer woke from sleep: checking the controllers")
                    for se in sessions():
                        se.many = many
                        if hasattr(se, "check_mode"):
                            try:
                                se.check_mode(now, resumed)
                            except Exception:  # noqa: BLE001
                                trouble(f"player {getattr(se, 'player_no', 1)}'s check_mode")
                        for job in (se.poll_battery, getattr(se, "watch_charge", lambda now: None),
                                    getattr(se, "keep_awake", lambda now: None),
                                    se.check_signal, se.idle_check,
                                    getattr(se, "off_check", lambda now: None)):
                            try:  # one failing check mustn't stop the others, or the input
                                job(now)
                            except Exception:  # noqa: BLE001
                                trouble(f"player {getattr(se, 'player_no', 1)}'s {job.__name__}")
                        se.active = path.stem if path != tuning.CONFIG_PATH else status.DEFAULT
                        if se.wake:  # a Player + G shortcut changed the choice
                            se.wake = False
                            next_game = next_note = 0.0
                except Exception:  # noqa: BLE001 - the input below must still be read
                    trouble("checks")
                try:
                    if now >= next_note:  # tell the app and tray what changed
                        next_note = now + 1
                        players = [{
                            "instance": getattr(sl.session, "instance", None),
                            "node": sl.session.node,
                            "player": sl.player, "binding": sl.binding, "desktop": bool(sl.session.desktop),
                            "light": light_hex(sl.session.shown_light) if sl.session.soft else None,
                            "name": sl.session.match.name,
                            "firmware": sl.session.firmware,
                            "ids": f"{sl.session.match.vendor:04x}:{sl.session.match.product:04x}",
                            "layout": sl.session.match.how,
                            "connection": sl.session.kind,
                            "battery": sl.session.battery,
                            "charging": sl.session.charge,
                            "hours_left": (sl.session.drain.hours_left()
                                           if hasattr(sl.session, "drain") else None),
                            "power": (sl.session.charge_watch.state()
                                      if hasattr(sl.session, "charge_watch") else None),
                            "signal": (sl.session.link_watch.summary()
                                       if getattr(sl.session, "link_watch", None) else None),
                            "dropouts": len([t for t in DROPOUTS if now - t <= DROPOUT_WINDOW]),
                            "sleep": getattr(sl.session, "sleep_now", "unknown"),
                            "can": sl.session.capabilities(),
                        } for sl in sorted(slots.values(), key=lambda sl: sl.player) if sl.session]
                        first = players[0] if players else {}
                        lead = sessions()[0] if sessions() else None
                        note = {
                            "connected": bool(players),
                            "connection": first.get("connection"),
                            "battery": first.get("battery"),
                            "charging": first.get("charging"),
                            "controllers": players,
                            "unrecognised": [{"name": m.name, "ids": f"{m.vendor:04x}:{m.product:04x}",
                                              "how": m.how, "reason": m.reason} for m in strangers],
                            "profile": None if path == tuning.CONFIG_PATH else path.stem,
                            "profile_name": ("All games (default)" if path == tuning.CONFIG_PATH else
                                             profiles.profiles().get(path.stem, path.stem)),
                            "choice": status.choice(),
                            "game": appid,
                            "version": __version__,
                            "ptt": _PTT["on"],
                            "playing": any(now - se.last_input < 120 for se in sessions()),
                            "desktop": any(se.desktop for se in sessions()),
                            "light": light_hex(lead.shown_light) if lead and lead.soft else None,
                        }
                        if note != shown:
                            if held and players != shown.get("controllers") and (
                                    [(c["player"], c["instance"], c["ids"]) for c in players] !=
                                    [(c["player"], c["instance"], c["ids"])
                                     for c in shown.get("controllers", [])]):
                                remember_players(players)
                            shown = note
                            try:
                                status.write(note)
                            except OSError as e:
                                log.debug("couldn't write the status note: %s", e)
                except Exception:  # noqa: BLE001
                    trouble("status note")
            try:  # the controllers' input: always reached, whatever failed above
                pads = {sl.pad.fd: sl for sl in slots.values()}
                reading = {sl.session.fd: sl for sl in slots.values() if sl.session}
                key_fds = {sl.session.commands.fd: sl for sl in slots.values()
                        if sl.session and getattr(sl.session, "commands", None)
                        and getattr(sl.session, "soft", False)}
                busy = {sl.player for sl in slots.values() if sl.session and sl.session.busy()}
                # Fast while something plays (turbo, a macro); 20 times a second with a
                # controller; with none, twice a second is plenty to notice one arriving
                # (and spares a laptop's battery). A game's rumble wakes it at once anyway.
                wait = 0.008 if busy else 0.05 if reading else IDLE_WAIT
                ready = readable(list(pads) + list(reading) + list(key_fds), wait)
                for fd in ready:
                    if fd in pads:
                        try:
                            pads[fd].pad.service_ff(pads[fd].mixer)
                        except OSError as e:  # usually a game closing mid-request
                            log.info("a rumble request didn't finish (%s); usually a game closing", e)
                        except Exception:  # noqa: BLE001 - a bad rumble request mustn't stop the pad
                            log.exception("rumble request failed")
                for sl in list(slots.values()):
                    se = sl.session
                    if se is None:
                        continue
                    try:
                        if se.fd in ready:
                            se.read()
                        cmds = getattr(se, "commands", None)
                        if cmds and (cmds.fd in ready or getattr(cmds, "events", None)):
                            se.read_keys()  # (or key messages kept while waiting for a reply)
                        if sl.player in busy:  # turbo, a macro, or the desktop pointer
                            se.render(time.monotonic())
                        level = sl.mixer.level()
                        if any(level) and not sl.rumbling and now >= sl.quiet_until:
                            log.info("a game started rumble on player %d (heavy %d, light %d, %s)",
                                     sl.player, *level, f"{sl.mixer.last_length} ms"
                                     if sl.mixer.last_length else "no set length")
                            sl.quiet_until = now + 10  # at most one line per 10 s
                        sl.rumbling = any(level)
                        se.find_tick(now)
                        if hasattr(se, "rainbow_tick"):
                            se.rainbow_tick(now)
                        if CAPTURE.active:
                            CAPTURE.changed("rumble", sl.player, level=list(level))
                        se.rumble(level)
                    except OSError:
                        drop(sl, now)
                    except Exception:  # noqa: BLE001 - a bug mustn't stop the driver
                        trouble(f"player {sl.player}")
                        se = sl.session  # (None if the error came after it was dropped)
                        for let_go in (getattr(se, "release_voice", None), sl.pad.neutral,  # never leave anything held down
                                       getattr(getattr(se, "kbd", None), "release_all", None),
                                       getattr(getattr(se, "mouse", None), "release", None)):
                            try:
                                if let_go:
                                    let_go()
                            except Exception:  # noqa: BLE001
                                pass
            except Exception:  # noqa: BLE001 - a bug in one part mustn't stop the driver
                trouble("input")
                time.sleep(0.1)  # and never spin on a repeating one
    finally:
        for sl in slots.values():
            if sl.session:
                try:
                    sl.session.close()
                except Exception:  # noqa: BLE001 - let go of the others whatever happens
                    log.exception("couldn't close player %d's controller cleanly", sl.player)
        apply_ptt(wait=10)
        if held:
            # systemd keeps the pads open: a restart takes them back, a real stop removes them.
            for sl in slots.values():
                sl.pad.neutral()
                try:
                    with open(effects_path(sl.player), "w") as f:
                        json.dump(sl.mixer.dump(), f)
                except OSError:
                    pass
            kbd.release_all()
            mouse.release()
        else:
            for sl in slots.values():
                sl.pad.close()
            kbd.close()
            mouse.close()
        status.clear()
        log.info("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
