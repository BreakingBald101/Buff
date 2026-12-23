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
from pathlib import Path

from buff import audio, caps, eq, micfilter, presets, profiles, programs, status, tuning

SOCKET = status.RUNTIME / "buff-menu.sock"
IDLE_CLOSE = 30.0  # seconds without a press before the menu closes by itself

# Where the menu sits (layer-shell edges), worked out without Qt so it can be tested
ANCHOR_TOP, ANCHOR_BOTTOM, ANCHOR_LEFT, ANCHOR_RIGHT = 1, 2, 4, 8
EDGE, TOP_GAP = 40, 60  # how far the menu keeps from the screen's edges


def menu_spot(position: str, x: float, y: float, screen: tuple[int, int],
              size: tuple[int, int]) -> tuple[int, tuple[int, int, int, int], tuple[int, int]]:
    """Where the menu goes: (layer-shell anchors, margins (left, top, right, bottom), and
    the top-left point for desktops without layer shell). x, y: for "custom", 0-1 across
    the room the screen leaves around the menu."""
    sw, sh = screen
    w, h = size
    if position == "custom":
        left = round(max(0.0, min(1.0, x)) * max(0, sw - w))
        top = round(max(0.0, min(1.0, y)) * max(0, sh - h))
        if y > 0.5:  # held from the bottom, so a longer page grows upwards
            return ANCHOR_BOTTOM | ANCHOR_LEFT, (left, 0, 0, sh - h - top), (left, top)
        return ANCHOR_TOP | ANCHOR_LEFT, (left, top, 0, 0), (left, top)
    col = "left" if "left" in position else "right" if "right" in position else "middle"
    row = "top" if "top" in position else "bottom" if "bottom" in position else "middle"
    anchors, margins = 0, [0, 0, 0, 0]
    if col == "left":
        anchors |= ANCHOR_LEFT
        margins[0] = EDGE
        px = EDGE
    elif col == "right":
        anchors |= ANCHOR_RIGHT
        margins[2] = EDGE
        px = sw - w - EDGE
    else:
        px = (sw - w) // 2
    if row == "top":
        anchors |= ANCHOR_TOP
        margins[1] = TOP_GAP
        py = TOP_GAP
    elif row == "bottom":
        anchors |= ANCHOR_BOTTOM
        margins[3] = TOP_GAP
        py = sh - h - TOP_GAP
    else:
        py = (sh - h) // 2
    return anchors, tuple(margins), (px, py)




# Desktops whose compositor (GNOME's Mutter) has no layer shell: asking Qt for it there
# leaves the overlay's windows unable to appear at all.
NO_LAYER_SHELL = {"GNOME", "PANTHEON", "UNITY", "BUDGIE-DESKTOP"}


def overlay_mode(env: dict, have_layer_lib: bool) -> str:
    """How the overlay's windows are made: "layer-shell" (Wayland desktops that support
    it: KDE, Sway, Hyprland), "xcb" (X11, or XWayland where there's no layer shell), or
    "plain" (Wayland with neither)."""
    wayland = env.get("WAYLAND_DISPLAY") or env.get("XDG_SESSION_TYPE") == "wayland"
    desktops = {d.strip().upper() for d in env.get("XDG_CURRENT_DESKTOP", "").split(":")}
    if wayland and have_layer_lib and not desktops & NO_LAYER_SHELL:
        return "layer-shell"
    if env.get("DISPLAY"):
        return "xcb"
    return "plain"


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


PAGES = {
    "main": ("profile", "desktop", "assign", "find", "volume", "game_volume", "chat_volume", "mic", "changer", "starter", "go:sound", "go:sticks",
             "go:controller", "make_profile", "restart"),
    "sound": ("back", "mic_level", "noise", "mic_sensitivity", "changer", "pitch", "eq", "surround", "night",
              "voice", "sidetone_via", "fix_sound"),
    "sticks": ("back", "right_same", "stick_side", "aim_preset", "deadzone", "outer", "curve", "x_speed", "y_speed", "anti",
               "swap_sticks", "sniper", "trigger_preset", "t_start", "t_end", "hair"),
    "controller": ("back", "paddle_preset", *(f"btn:{b}" for b in tuning.EXTRA_BUTTONS
                                               if b != "PROFILE"),
                   "rumble_preset", "rumble", "min_ms", "heavy", "light_motor", "light"),
}
PAGE_TITLES = {"main": "", "sound": "Sound", "sticks": "Sticks and triggers",
               "controller": "Buttons, rumble and light"}
CONFIG_TOGGLES = ("swap_sticks", "right_same")
BUTTON_NAMES = {"PADDLE_L1": "Paddle P1", "PADDLE_L2": "Paddle P2", "PADDLE_R1": "Paddle P3",
                "PADDLE_R2": "Paddle P4", "SAX_L": "Side button S1", "SAX_R": "Side button S2"}
# Choices that take effect on A, not while scrolling through them
PRESETS = {
    "starter": [(k, v["title"]) for k, v in presets.STARTERS.items()],
    "aim_preset": [("default", "Default"), ("precise", "Precise aiming"),
                   ("fast", "Fast turning"), ("competitive", "Competitive"),
                   ("worn", "Worn stick")],
    "trigger_preset": [("normal", "Normal"), ("short", "Short pull"), ("hair", "Hair trigger")],
    "paddle_preset": [("face", "Face buttons"), ("sticks", "Stick clicks"),
                      ("clear", "Clear paddles")],
    "rumble_preset": [("subtle", "Subtle"), ("normal", "Normal"), ("strong", "Strong")],
}
# Sliders: (setting, step, lowest, highest, shown as percent)
SLIDERS = {
    "mic_sensitivity": ("mic_sensitivity", 0.01, 0.0, 1.0, True),
    "min_ms": ("min_ms", 1, 0, 300, False),
    "deadzone": ("deadzone", 0.01, 0.0, 0.5, True), "outer": ("outer", 0.01, 0.5, 1.0, True),
    "curve": ("curve", 0.01, 0.3, 3.0, False), "x_speed": ("x_speed", 0.01, 0.25, 2.0, True),
    "y_speed": ("y_speed", 0.01, 0.25, 2.0, True), "anti": ("anti", 0.01, 0.0, 0.4, True),
    "t_start": ("t_start", 0.01, 0.0, 0.9, True), "t_end": ("t_end", 0.01, 0.1, 1.0, True),
    "rumble": ("rumble", 0.01, 0.0, 5.0, True), "heavy": ("rumble_heavy", 0.01, 0.0, 2.0, True),
    "light_motor": ("rumble_light", 0.01, 0.0, 2.0, True),
    "sniper": ("sniper_speed", 0.01, 0.1, 0.9, True), "light": ("light_brightness", 0.01, 0.0, 1.0, True),
}
NAMES = {"profile": "Settings", "volume": "Volume", "game_volume": "Game volume",
         "chat_volume": "Chat volume", "mic": "Mic",
         "starter": "Starter setup", "go:sound": "Sound", "go:sticks": "Sticks and triggers",
         "go:controller": "Buttons, rumble and light",
         "make_profile": "Profile for this game", "back": "Back",
         "mic_sensitivity": "Mic sensitivity", "mic_level": "Mic level", "noise": "Mic noise filter", "eq": "Equalizer",
         "surround": "Virtual surround", "night": "Night mode", "voice": "Hear your own voice",
         "sidetone_via": "Monitor through",
         "right_same": "Link both sticks", "stick_side": "Adjust", "swap_sticks": "Swap sticks",
         "min_ms": "Shortest rumble", "aim_preset": "Aim preset", "deadzone": "Dead zone", "outer": "Full push at",
         "curve": "Aim feel", "x_speed": "Left/right speed", "y_speed": "Up/down speed",
         "anti": "Skip the game's dead zone", "trigger_preset": "Trigger preset",
         "t_start": "Triggers start at", "t_end": "Triggers full at", "hair": "Hair triggers",
         "paddle_preset": "Paddle layout", "rumble_preset": "Rumble preset",
         "rumble": "Rumble strength", "heavy": "Heavy motor", "light_motor": "Light motor",
         "sniper": "Sniper speed", "light": "Light brightness", "changer": "Voice changer",
         "pitch": "Own pitch", "restart": "Restart Buff", "desktop": "Desktop mode", "assign": "Player slot",
         "find": "Find the other controllers", "fix_sound": "Fix my sound"}
# Sliders that speed up while held. Not the volumes in your own ears.
FAST_ROWS = (*SLIDERS, "pitch", "mic_level")
STICK_ROWS = tuple(presets.STICKS["default"])
APP_VOLUMES = {"game_volume": "game", "chat_volume": "chat"}
PAGE_FILE = status.RUNTIME / "buff-menu-page"  # the driver reads it: B goes back or closes


def target_name(target: str) -> str:
    names = dict(tuning.TARGET_NAMES)
    if target in names:
        return names[target]
    if target.startswith(tuning.KEY_PREFIX):
        return "Key " + target[len(tuning.KEY_PREFIX):].title()
    return target


def page_rows(page: str, order: dict, hidden: list) -> tuple[str, ...]:
    """A page's rows in the user's order, without the hidden ones. Rows Buff adds later
    go in their usual place; Back stays first; a page never ends up empty."""
    default = PAGES[page]
    saved = [r for r in order.get(page, []) if r in default and r != "back"]
    rows = list(saved)
    for i, r in enumerate(default):  # new or unsaved rows: after the row before them
        if r in rows or r == "back":
            continue
        before = [d for d in default[:i] if d in rows]
        rows.insert(rows.index(before[-1]) + 1 if before else 0, r)
    shown = [r for r in rows if r not in hidden]
    if not shown:
        shown = [r for r in default if r != "back"]
    return (("back",) if "back" in default else ()) + tuple(shown)


# What a row needs from the controller (see caps); rows not listed work with any.
ROW_NEEDS = {**{r: "headset" for r in ("mic", "changer", "mic_level", "noise", "mic_sensitivity", "pitch",
                                       "voice", "sidetone_via", "fix_sound")},  # (volume, eq, surround, night: any output)
             **{r: "rumble" for r in ("rumble_preset", "rumble", "min_ms", "heavy", "light_motor")},
             "light": "lights"}
PADDLES = ("PADDLE_L1", "PADDLE_L2", "PADDLE_R1", "PADDLE_R2")


def usable(row: str, found: dict | None) -> bool:
    if row.startswith("btn:"):
        return caps.has(found, row[4:])
    if row == "paddle_preset":
        return any(caps.has(found, p) for p in PADDLES)
    return caps.can(found, ROW_NEEDS.get(row, ""))


def row_label(row: str) -> str:
    """A row's name for the app's layout editor."""
    if row.startswith("btn:"):
        return BUTTON_NAMES.get(row[4:], row[4:])
    return NAMES.get(row, row)


def page_path(player):
    return PAGE_FILE if player == 1 else PAGE_FILE.with_name(f"buff-menu-page-{player}")


class Menu:
    """The pages of the quick menu and what left, right, A and B do on each. Kept free of
    Qt so it can be tested; the overlay draws it."""

    def __init__(self, page_file: Path = PAGE_FILE, player=None) -> None:
        self.player = player
        self.page = "main"
        self.row = 0
        self.page_file = page_file
        self.note: dict = {}
        self.path = tuning.CONFIG_PATH
        self.cfg = tuning.Config()
        self.look = tuning.Config()
        self.sound: dict = {}
        self.picks: dict[str, int] = {}  # where each preset row is pointing
        self.dirty = False  # settings changed and not yet saved
        self.message = ""  # a word after A does something
        self.confirm_restart = False
        self.restarting = False
        self.shortcut = ""  # the button that opened it, when the settings leave that to Buff
        self.reload()

    @property
    def ROWS(self) -> tuple[str, ...]:
        return self.rows(self.page)

    def rows(self, page: str) -> tuple[str, ...]:
        """The page's rows, without those the connected controller can't use (and links
        to pages left with nothing on them)."""
        found = self.note.get("can") if self.player else caps.combined(self.note)
        rows = page_rows(page, self.look.menu_order, self.look.menu_hidden)
        out = tuple(r for r in rows if usable(r, found))
        if not self.player or not self.note.get("binding"):
            out = tuple(r for r in out if r != "assign")
        if len(self.note.get("controllers") or []) < 2:  # (only one: it's the one in hand)
            out = tuple(r for r in out if r != "find")
        if page != "main":
            return out
        return tuple(r for r in out if not r.startswith("go:")
                     or any(x != "back" for x in self.rows(r[3:]))) or ("profile",)

    def go(self, page: str) -> None:
        came_from = self.page
        self.page, self.message = page, ""
        rows = self.rows(page)
        self.row = rows.index("go:" + came_from) if page == "main" and "go:" + came_from in rows \
            else (1 if page != "main" and len(rows) > 1 else 0)
        try:
            self.page_file.write_text(page)
        except OSError:
            pass

    def player_note(self):
        note = status.read()
        if self.player:
            players = sorted(note.get("controllers", []), key=lambda c: c.get("player") != self.player)
            if players and players[0].get("player") == self.player:
                note = note | players[0] | {"controllers": players}
                from buff import pins
                pid = pins.controller_pin(note.get("ids", ""), note.get("instance"))
                if pid and profiles.is_id(pid) and profiles.path_for(pid).exists():
                    note.update(profile=pid, profile_name=profiles.profiles().get(pid, pid), pinned=True)
        return note

    def reload(self) -> None:
        self.destination = self.player
        self.note = self.player_note()
        self.path = config_path(self.note)
        self.edit_right = True
        self.cfg = tuning.load(self.path)
        self.look = tuning.load(tuning.CONFIG_PATH)  # the menu's own layout: all games
        self.read_sound()
        self.go("main")

    def read_sound(self) -> None:
        out, mic = audio.output_in_use(), audio.source()
        self.sound = {"out": out, "mic": mic,
                      "volume": audio.volume("sink", out), "muted": audio.muted("sink", out),
                      "mic_level": audio.volume("source", mic),
                      "mic_muted": audio.muted("source", mic), "apps": audio.app_volumes()}

    # -- showing
    def switch_desktop(self) -> None:
        if not self.note.get("connected"):
            return
        status.ask_desktop(self.player) if self.player else status.ask_desktop()
        on = not self.note.get("desktop")
        self.note["desktop"] = on  # the driver's note catches up within a second
        self.message = ("Desktop mouse: A or RT clicks, B right-clicks"
                        if on else "Desktop mode off: games get the controller again")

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
        self.edit_right = True
        self.cfg = tuning.load(self.path)
        self.note["profile_name"] = label

    def game(self) -> tuple[str | None, str]:
        appid = self.note.get("game")
        if not appid:
            return None, ""
        name = profiles.profiles().get(appid) or profiles.steam_games().get(appid) \
            or profiles.running_programs().get(appid) or f"game {appid}"
        return appid, name

    def value(self, row: str) -> str:
        s, c = self.sound, self.cfg
        if row == "stick_side":
            return "Both sticks" if c.right_same else ("Right stick" if self.edit_right else "Left stick")
        if row == "min_ms":
            return f"{c.min_ms} ms" if c.min_ms else "Off"
        if row in CONFIG_TOGGLES:
            return "On" if getattr(c, row) else "Off"
        if row == "profile":
            return self.note.get("profile_name") or "All games (default)"
        if row.startswith("go:") or row == "back":
            return "›" if row != "back" else ""
        if row in PRESETS:
            options = PRESETS[row]
            label = options[self.picks.get(row, 0) % len(options)][1]
            return label + "  (A to use)"
        if row in SLIDERS:
            key, _step_, _lo, _hi, pct = SLIDERS[row]
            v = getattr(c, self.field(row))
            if row == "rumble" and v == 0:
                return "Off"
            if row == "anti" and v == 0:
                return "Off"
            if row == "curve":
                return "Normal" if v == 1 else (f"Finer ({v:g})" if v > 1 else f"Quicker ({v:g})")
            return _pct(v) if pct else f"{v:g}"
        if row.startswith("btn:"):
            b = row[4:]
            if b in (self.shortcut, c.menu_button, tuning.load(tuning.CONFIG_PATH).menu_button):
                return "opens this menu"
            target = c.buttons.get(b, "none")
            if target == "none":
                return tuning.none_label(b, "none", self.look.history_button).replace(
                    "Own: ", "own: ")
            return target_name(target)
        if row == "make_profile":
            appid, name = self.game()
            if not appid:
                return "start a game first"
            if appid in profiles.profiles():
                return f"{name} has one"
            return "A: make one"
        if row == "hair":
            return "On" if c.hair else "Off"
        if row == "changer":
            if not micfilter.voices_available():
                return "needs a plugin (see the app)"
            return micfilter.VOICES.get(c.voice, ("Off",))[0]
        if row == "pitch":
            return f"{c.voice_pitch:.2f}×"
        if row == "restart":
            return "A twice: restart" if not self.confirm_restart else "A again to restart"
        if row == "fix_sound":
            return "A: reset the headset"
        if row == "find":
            return "A: buzz and flash them"
        if row == "assign":
            if self.destination == self.player:
                return f"P{self.player} (current)"
            occupied = any(c["player"] == self.destination for c in self.note["controllers"])
            return ("Swap with " if occupied else "Move to ") + f"P{self.destination}"
        if row == "desktop":
            if not self.note.get("connected"):
                return "no controller"
            return "On" if self.note.get("desktop") else "Off"
        if row == "volume":
            if s.get("volume") is None:
                return "no sound output"
            suffix = " (boost)" if s["volume"] > 100 else ""
            return f"{s['volume']}%" + (" (muted)" if s.get("muted") else suffix)
        if row in APP_VOLUMES:
            now = (s.get("apps") or {}).get(APP_VOLUMES[row])
            return f"{now[0]}%" + (" (muted)" if now[1] else "") if now else "not playing"
        if row == "mic":
            if self.note.get("ptt"):
                return "Push to talk"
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
        if row == "sidetone_via":
            return {"raw": "Direct mic", "buff": "Buff effects"}.get(c.sidetone_via, "Controller")
        if row == "voice":
            if c.sidetone < 0:
                return "As it is"
            return "Off" if c.sidetone == 0 else f"{c.sidetone}%"
        return ""

    def field(self, row: str) -> str:
        """The setting a slider row changes: respect the selected stick."""
        key = SLIDERS[row][0]
        return "r_" + key if row in STICK_ROWS and not self.cfg.right_same and self.edit_right else key

    def name(self, row: str) -> str:
        if row in (*STICK_ROWS, "aim_preset") and not self.cfg.right_same:
            return ("R · " if self.edit_right else "L · ") + NAMES[row]
        if row.startswith("btn:"):
            b = row[4:]
            return BUTTON_NAMES.get(b, b)
        return NAMES[row]

    def kind(self, row: str) -> tuple[str, float | None]:
        """How to draw a row: ("nav" | "back" | "toggle" | "slider" | "choice" | "action" |
        "value", and for toggles 1/0, for sliders how full)."""
        c = self.cfg
        if row.startswith("go:"):
            return "nav", None
        if row == "back":
            return "back", None
        if row in PRESETS or row in ("make_profile", "restart", "fix_sound"):
            return "action", None
        if row in ("surround", "night", "noise", "hair", "desktop", *CONFIG_TOGGLES):
            v = self.value(row)
            return ("toggle", 1.0 if v == "On" else 0.0) if v in ("On", "Off") else ("value", None)
        if row == "mic":
            v = self.value(row)
            return ("toggle", 0.0 if v == "Muted" else 1.0) if v in ("On", "Muted") else ("value", None)
        if row in SLIDERS:
            key, _st, lo, hi, _p = SLIDERS[row]
            v = getattr(c, self.field(row))
            return "slider", (v - lo) / (hi - lo) if hi > lo else 0.0
        if row == "volume" and self.sound.get("volume") is not None:
            return "slider", min(1.0, self.sound["volume"] / tuning.PLAYBACK_MAX)
        if row in APP_VOLUMES and (now := (self.sound.get("apps") or {}).get(APP_VOLUMES[row])):
            return "slider", min(1.0, now[0] / 100)
        if row == "mic_level" and self.sound.get("mic_level") is not None:
            return "slider", self.sound["mic_level"] / 300
        if row == "voice" and c.sidetone >= 0:
            return "slider", c.sidetone / 100
        if row == "pitch":
            return "slider", (c.voice_pitch - 0.5) / 1.5
        return "choice", None

    def lines(self) -> list[tuple[str, str, bool]]:
        return [(self.name(r), self.value(r), i == self.row) for i, r in enumerate(self.ROWS)]

    # -- pressing
    def press(self, button: str, steps: int = 1) -> None:
        """up / down / left / right / a / b (closing from the first page is the driver's).
        steps: how far a setting's slider goes, more while left or right stays held."""
        self.message = ""
        self.row = min(self.row, len(self.ROWS) - 1)  # (rows can go when a controller does)
        row = self.ROWS[self.row]
        if not (button == "a" and row == "restart"):
            self.confirm_restart = False
        if button == "up":
            self.row = (self.row - 1) % len(self.ROWS)
        elif button == "down":
            self.row = (self.row + 1) % len(self.ROWS)
        elif button == "b":
            if self.page != "main":
                self.go("main")
        elif button == "a" and (row.startswith("go:") or row == "back"):
            self.go("main" if row == "back" else row[3:])
        elif button == "a" and row in PRESETS:
            self.use_preset(row)
        elif button == "a" and row == "make_profile":
            self.make_profile()
        elif row == "assign" and button in ("a", "left", "right"):
            if button != "a":
                self.destination = (self.destination - 1 + (1 if button == "right" else -1)) % 4 + 1
                self.message = "Press confirm to switch players"
            elif self.destination != self.player:
                self.save_now()
                sent = status.ask_assignment(self.note["controllers"], self.player, self.destination)
                self.message = "Switching players…" if sent else "Couldn't switch players"
        elif button in ("a", "left", "right") and row == "desktop":
            self.switch_desktop()
        elif button == "a" and row == "find":
            status.ask_find(others=True)
            self.message = "Buzzing and flashing the other controllers for 10 seconds"
        elif button == "a" and row == "fix_sound":
            self.save_now()
            status.ask_fix_sound()
            self.message = "Fixing your sound: a few seconds of silence…"
        elif button == "a" and row == "restart":
            if self.confirm_restart:
                self.save_now()
                self.restarting = True
                self.message = "Restarting Buff…"
                programs.restart_detached()
            else:
                self.confirm_restart = True
                self.message = "Press A again to restart the driver, icon and this menu"
            return
        elif button in ("left", "right", "a"):
            if row.startswith("go:") or row == "back":
                if button == "right" and row != "back":
                    self.go(row[3:])
                elif button == "left" and row == "back":
                    self.go("main")
                return
            if row not in FAST_ROWS or button == "a":
                steps = 1
            self.change(row, -steps if button == "left" else steps)

    def use_preset(self, row: str) -> None:
        key, label = PRESETS[row][self.picks.get(row, 0) % len(PRESETS[row])]
        c = self.cfg
        if row == "starter":
            self.cfg = presets.starter(c, key)
        elif row == "aim_preset":
            presets.sticks(c, key, right=self.edit_right)
        elif row == "trigger_preset":
            presets.set_values(c, presets.TRIGGERS[key])
        elif row == "paddle_preset":
            presets.paddles(c, key)
        elif row == "rumble_preset":
            presets.set_values(c, presets.RUMBLE[key])
        self.dirty = True
        self.message = f"{label}: done"

    def make_profile(self) -> None:
        appid, name = self.game()
        if not appid or appid in profiles.profiles():
            return
        self.save_now()
        profiles.save(self.cfg, appid, name)
        status.choose(status.AUTO)
        self.show_choice(status.AUTO)
        self.message = f"Made a profile for {name}"

    def change(self, row: str, d: int) -> None:
        c, s = self.cfg, self.sound
        if row == "stick_side":
            if c.right_same:
                self.message = "Turn off Link both sticks to adjust one stick"
            else:
                self.edit_right = not self.edit_right
            return
        if row == "right_same" and c.right_same:
            for field in STICK_ROWS:
                setattr(c, "r_" + field, getattr(c, field))
        if row in CONFIG_TOGGLES:
            setattr(c, row, not getattr(c, row))
            self.dirty = True
            return
        if row in PRESETS:
            self.picks[row] = (self.picks.get(row, 0) + d) % len(PRESETS[row])
            return
        if row in SLIDERS:
            if row == "mic_sensitivity" and not (c.noise_filter and micfilter.available()):
                self.message = "Enable the mic noise filter to use sensitivity"
                return
            _key, step, lo, hi, _pct_ = SLIDERS[row]
            key = self.field(row)
            if row == "deadzone":
                hi = min(hi, getattr(c, self.field("outer")) - step)
            elif row == "outer":
                lo = max(lo, getattr(c, self.field("deadzone")) + step)
            elif row == "t_start":
                hi = min(hi, c.t_end - step)
            elif row == "t_end":
                lo = max(lo, c.t_start + step)
            setattr(c, key, _step(getattr(c, key), step * d, lo, hi))
            self.dirty = True
            return
        if row.startswith("btn:"):
            b = row[4:]
            if self.value(row) == "opens this menu":
                return
            choices = [t for t, _ in tuning.TARGET_NAMES]
            now = c.buttons.get(b, "none")
            i = choices.index(now) if now in choices else 0
            c.buttons[b] = choices[(i + d) % len(choices)]
            self.dirty = True
            return
        if row == "hair":
            c.hair = not c.hair
            self.dirty = True
            return
        if row == "changer":
            if not micfilter.voices_available():
                return
            order = list(micfilter.VOICES)
            i = order.index(c.voice) if c.voice in order else 0
            c.voice = order[(i + d) % len(order)]
            if c.voice != "off":
                self.message = ("Use Buff Mic in your game" if c.sidetone_via == "buff" and c.sidetone > 0
                                else "To hear it: Sound → Monitor through → Buff effects")
            self.dirty = True
            return
        if row == "pitch":
            c.voice_pitch = _step(c.voice_pitch, 0.01 * d, 0.5, 2.0)
            if c.voice != "custom" and micfilter.voices_available():
                c.voice = "custom"
            self.dirty = True
            return
        if row in ("restart", "find", "fix_sound"):
            return
        if row == "make_profile":
            return
        if row == "profile":
            if self.note.get("pinned"):
                self.message = "This controller has a fixed profile in Tools"
                return
            self.save_now()
            order = [status.AUTO, status.DEFAULT] + list(profiles.profiles())
            current = status.choice()
            current = current if current in order else status.AUTO
            pick = order[(order.index(current) + d) % len(order)]
            status.choose(pick)
            self.show_choice(pick)
            return
        if row == "volume":
            audio.nudge_volume(d)
        elif row in APP_VOLUMES:
            if not (s.get("apps") or {}).get(APP_VOLUMES[row]):
                self.message = f"No {APP_VOLUMES[row]} is playing sound right now"
            audio.nudge_app_volume(APP_VOLUMES[row], d)
        elif row == "mic":
            if not status.read().get("ptt"):
                audio.toggle_mic()
        elif row == "mic_level":
            if s.get("mic_level") is not None:
                audio.set_volume("source", s["mic"], s["mic_level"] + d)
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
            if self.value(row) not in ("On", "Off"):
                self.message = "Buff's app can install it: Settings → Sound"
                return
            key = {"surround": "surround", "night": "night", "noise": "noise_filter"}[row]
            setattr(c, key, not getattr(c, key))
            self.dirty = True
        elif row == "sidetone_via":
            modes = ("controller", "buff", "raw")
            old = c.sidetone_via
            c.sidetone_via = modes[(modes.index(old) + d) % len(modes)]
            if old == "controller" and c.sidetone > 20:
                c.sidetone = 20
                self.message = "Starting at 20% to avoid a sudden volume jump"
            self.dirty = True
        elif row == "voice":
            c.sidetone = int(_step(max(0, c.sidetone), d, 0, 100))
            self.dirty = True
        self.read_sound()
        self.keep_levels()

    def keep_levels(self) -> None:
        """If these settings keep their own volume and mic level, keep the new ones."""
        s, c = self.sound, self.cfg
        if c.volume >= 0 and s.get("volume") is not None and s["volume"] != c.volume:
            c.volume, self.dirty = s["volume"], True
        if c.mic_level >= 0 and s.get("mic_level") is not None and s["mic_level"] != c.mic_level:
            c.mic_level, self.dirty = s["mic_level"], True

    def save_now(self) -> None:
        if self.dirty:
            save_settings(self.cfg, self.path)
            self.dirty = False
