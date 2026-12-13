"""The quick menu: a small panel over the game, opened from a controller button.

The driver owns the button. While the menu is open it keeps the controller's input away
from the game and sends the d-pad, A and B here, over a local socket, as short JSON
messages. The panel itself lives in Buff's tray program (buff/tray.py), which is always
running in the desktop session; if it isn't, the driver doesn't open the menu at all, so
the game never loses the controller to a menu nobody can see.

The same socket carries the small on-screen pop-ups for volume and mic changes.

Changes made in the menu apply at once. Settings that belong to a profile (equalizer,
own voice, rumble, sniper, light) are saved to the settings in use; volume and mic are
the computer's own sound settings.
"""

from __future__ import annotations

import json
import socket
import time
from pathlib import Path

from buff import audio, eq, profiles, status, tuning

SOCKET = status.RUNTIME / "buff-menu.sock"
IDLE_CLOSE = 30.0  # seconds without a press before the menu closes by itself


def send(message: dict, path: Path = SOCKET) -> bool:
    """Tell the tray program something. False if it isn't listening."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.sendto(json.dumps(message).encode(), str(path))
        return True
    except OSError:
        return False


# ---- what's in the menu ---------------------------------------------------------------

def _pct(v: float) -> str:
    return f"{round(v * 100)}%"


def _step(value: float, delta: float, lo: float, hi: float) -> float:
    return round(max(lo, min(hi, value + delta)), 4)


def config_path(note: dict) -> Path:
    stem = note.get("profile")
    return profiles.path_for(stem) if stem else tuning.CONFIG_PATH


def save_settings(cfg: tuning.Config, path: Path) -> None:
    if path == tuning.CONFIG_PATH:
        tuning.save(cfg, path)
    else:
        profiles.save(cfg, path.stem, profiles.profiles().get(path.stem, path.stem))


def eq_name(cfg: tuning.Config) -> str:
    if not cfg.eq:
        return "Off"
    for name, bands in eq.PRESETS.items():
        if [float(b) for b in bands] == [float(b) for b in cfg.eq_bands]:
            return name
    return "Your own"


class Menu:
    """The rows of the quick menu and what left, right and A do to each. Kept free of
    Qt so it can be tested; the tray draws it."""

    ROWS = ("profile", "volume", "mic", "mic_level", "noise", "eq", "surround", "night", "voice",
            "rumble", "sniper", "light")
    NAMES = {"profile": "Settings", "volume": "Headset volume", "mic": "Mic",
             "mic_level": "Mic level", "noise": "Mic noise filter", "eq": "Equalizer",
             "surround": "Virtual surround", "night": "Night mode", "voice": "Hear your own voice",
             "rumble": "Rumble", "sniper": "Sniper speed", "light": "Light brightness"}

    def __init__(self) -> None:
        self.row = 0
        self.note: dict = {}
        self.path = tuning.CONFIG_PATH
        self.cfg = tuning.Config()
        self.sound: dict = {}
        self.dirty = False  # settings changed and not yet saved
        self.reload()

    def reload(self) -> None:
        self.note = status.read()
        self.path = config_path(self.note)
        self.cfg = tuning.load(self.path)
        self.read_sound()

    def read_sound(self) -> None:
        out, mic = audio.sink(), audio.source()
        self.sound = {"out": out, "mic": mic,
                      "volume": audio.volume("sink", out), "muted": audio.muted("sink", out),
                      "mic_level": audio.volume("source", mic),
                      "mic_muted": audio.muted("source", mic)}

    # -- showing
    def header(self) -> str:
        bits = ["Buff"]
        c = (self.note.get("controllers") or [{}])[0]
        if c.get("battery") is not None:
            bits.append(f"battery {c['battery']}%"
                        + (" charging" if c.get("charging") == status.CHARGING else ""))
        bits.append(time.strftime("%H:%M"))
        return " · ".join(bits)

    def show_choice(self, pick: str) -> None:
        """Load the settings a profile choice means (the driver follows within a second)."""
        names = profiles.profiles()
        if pick == status.DEFAULT:
            self.path, label = tuning.CONFIG_PATH, "All games (default)"
        elif pick == status.AUTO:
            self.path = profiles.active(self.note.get("game"))
            label = "Follow the game: " + ("All games (default)" if self.path == tuning.CONFIG_PATH
                                           else names.get(self.path.stem, self.path.stem))
        else:
            self.path, label = profiles.path_for(pick), names.get(pick, pick)
        self.cfg = tuning.load(self.path)
        self.note["profile_name"] = label

    def value(self, row: str) -> str:
        s, c = self.sound, self.cfg
        if row == "profile":
            return self.note.get("profile_name") or "All games (default)"
        if row == "volume":
            if s.get("volume") is None:
                return "no headset"
            return f"{s['volume']}%" + (" (muted)" if s.get("muted") else "")
        if row == "mic":
            return "no mic" if s.get("mic_muted") is None else ("Muted" if s["mic_muted"] else "On")
        if row == "mic_level":
            return "no mic" if s.get("mic_level") is None else f"{s['mic_level']}%"
        if row == "eq":
            return eq_name(c)
        if row in ("surround", "night", "noise"):
            key = {"surround": "surround", "night": "night", "noise": "noise_filter"}[row]
            missing = (row == "night" and eq.plugin(eq.COMPRESSOR) is None) or (
                row == "noise" and eq.plugin(eq.NOISE) is None)
            return "needs a plugin (see the app)" if missing else ("On" if getattr(c, key) else "Off")
        if row == "voice":
            if c.sidetone < 0:
                return "As it is"
            return "Off" if c.sidetone == 0 else f"{c.sidetone}%"
        if row == "rumble":
            return "Off" if c.rumble == 0 else _pct(c.rumble)
        if row == "sniper":
            return _pct(c.sniper_speed)
        if row == "light":
            return _pct(c.light_brightness)
        return ""

    def lines(self) -> list[tuple[str, str, bool]]:
        return [(self.NAMES[r], self.value(r), i == self.row) for i, r in enumerate(self.ROWS)]

    # -- pressing
    def press(self, button: str) -> None:
        """up / down / left / right / a (b and closing are the driver's)."""
        if button == "up":
            self.row = (self.row - 1) % len(self.ROWS)
        elif button == "down":
            self.row = (self.row + 1) % len(self.ROWS)
        elif button in ("left", "right", "a"):
            self.change(self.ROWS[self.row], -1 if button == "left" else 1)

    def change(self, row: str, d: int) -> None:
        c, s = self.cfg, self.sound
        if row == "profile":
            self.save_now()
            order = [status.AUTO, status.DEFAULT] + list(profiles.profiles())
            current = status.choice()
            current = current if current in order else status.AUTO
            pick = order[(order.index(current) + d) % len(order)]
            status.choose(pick)
            self.show_choice(pick)
            return
        if row == "volume":
            audio.nudge_volume(5 * d)
        elif row == "mic":
            audio.toggle_mic()
        elif row == "mic_level":
            if s.get("mic_level") is not None:
                audio.set_volume("source", s["mic"], s["mic_level"] + 10 * d)
        elif row == "eq":
            names = ["Off", *eq.PRESETS]
            now = eq_name(c)
            i = names.index(now) if now in names else 0
            pick = names[(i + d) % len(names)]
            c.eq = pick != "Off"
            if c.eq:
                c.eq_bands = [float(b) for b in eq.PRESETS[pick]]
            self.dirty = True
        elif row in ("surround", "night", "noise"):
            key = {"surround": "surround", "night": "night", "noise": "noise_filter"}[row]
            setattr(c, key, not getattr(c, key))
            self.dirty = True
        elif row == "voice":
            c.sidetone = int(_step(max(0, c.sidetone), 10 * d, 0, 100))
            self.dirty = True
        elif row == "rumble":
            c.rumble = _step(c.rumble, 0.25 * d, 0.0, 5.0)
            self.dirty = True
        elif row == "sniper":
            c.sniper_speed = _step(c.sniper_speed, 0.05 * d, 0.1, 0.9)
            self.dirty = True
        elif row == "light":
            c.light_brightness = _step(c.light_brightness, 0.1 * d, 0.0, 1.0)
            self.dirty = True
        self.read_sound()

    def save_now(self) -> None:
        if self.dirty:
            save_settings(self.cfg, self.path)
            self.dirty = False
