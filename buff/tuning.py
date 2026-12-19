"""Settings: stick and trigger tuning, and what each extra button does.

Lives in ~/.config/buff/config.toml. A missing file or setting means the default,
and the defaults change nothing: the pad behaves exactly like the hardware.
"""

from __future__ import annotations

import json
import math
try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # Python 3.10 (Ubuntu 22.04, Mint 21): the same thing, packaged
    import tomli as tomllib
from dataclasses import dataclass, field
import os
from pathlib import Path

from buff.mapping import CONFIG_DIR

CONFIG_PATH = CONFIG_DIR / "config.toml"
PLAYBACK_MAX = 150

# What a button can be set to do on the virtual Xbox pad.
TARGETS = {"A", "B", "X", "Y", "LB", "RB", "VIEW", "MENU", "HOME", "LS", "RS",
           "DUP", "DDOWN", "DLEFT", "DRIGHT", "LT", "RT", "none"}
AUDIO_TARGETS = {"audio:mic": "Mute or unmute the headset mic",
                 "audio:up": "Headset volume up", "audio:down": "Headset volume down",
                 "audio:ptt": "Push to talk: the mic is on only while it's held"}
TARGET_NAMES = [
    ("none", "Nothing"), ("A", "A"), ("B", "B"), ("X", "X"), ("Y", "Y"),
    ("LB", "Left bumper"), ("RB", "Right bumper"), ("LT", "Left trigger (full pull)"),
    ("RT", "Right trigger (full pull)"), ("LS", "Left stick click"),
    ("RS", "Right stick click"), ("DUP", "D-pad up"), ("DDOWN", "D-pad down"),
    ("DLEFT", "D-pad left"), ("DRIGHT", "D-pad right"), ("VIEW", "View"),
    ("MENU", "Menu"), ("HOME", "Guide / home"),
    ("macro:1", "Macro 1"), ("macro:2", "Macro 2"), ("macro:3", "Macro 3"),
    ("audio:mic", "Mute mic (on/off)"), ("audio:up", "Headset volume up"),
    ("audio:down", "Headset volume down"), ("audio:ptt", "Push to talk (hold)"),
]
VOICES = ("off", "deep", "high", "chipmunk", "robot", "radio", "monster", "alien", "custom")
KEY_PREFIX = "key:"  # e.g. "key:R", "key:LEFTSHIFT", "key:F5": a keyboard key


def key_code(target: str) -> int | None:
    """The Linux key code for a "key:NAME" target, or None if it isn't one."""
    if not target.startswith(KEY_PREFIX):
        return None
    from buff import ecodes

    return ecodes.code("KEY_" + target[len(KEY_PREFIX):].upper())


MACROS = ("1", "2", "3")
TURBO_ABLE = ["A", "B", "X", "Y", "LB", "RB", "LT", "RT", "LS", "RS",
              "DUP", "DDOWN", "DLEFT", "DRIGHT"]


SOUND_PREFIX = "sound:"  # the soundboard: "sound:airhorn.wav" plays that file from the sounds folder


def is_target(target: str) -> bool:
    return (target in TARGETS or target in AUDIO_TARGETS or key_code(target) is not None
            or target in {f"macro:{m}" for m in MACROS} or is_sound(target))


def is_sound(target: str) -> bool:
    name = target[len(SOUND_PREFIX):]
    return target.startswith(SOUND_PREFIX) and bool(name) and "/" not in name and name[0] != "."


def _bindings(c: "Config") -> set[str]:
    result = set(c.buttons.values()) | set(c.hold.values()) | set(c.double.values())
    if c.shift_button != "none":
        result.update(c.shift_buttons.values())
    return result


def uses_sounds(c: "Config") -> bool:
    return any(is_sound(t) for t in _bindings(c))


def uses_ptt(c: "Config") -> bool:
    """Whether any button is push to talk (then the mic stays muted unless it's held)."""
    return "audio:ptt" in _bindings(c)


def parse_macro(text: str) -> list[tuple[frozenset[str], int]] | None:
    """'A 60, B+X 120' -> [({A}, 60), ({B, X}, 120)]; None if it doesn't make sense.
    Each step's buttons are held for its milliseconds; a step with no buttons ("wait
    200") just waits."""
    steps = []
    for part in [x.strip() for x in text.split(",") if x.strip()]:
        bits = part.split()
        if len(bits) != 2 or not bits[1].isdigit() or not 10 <= int(bits[1]) <= 5000:
            return None
        names = frozenset() if bits[0].lower() == "wait" else frozenset(bits[0].split("+"))
        if any(not (n in TARGETS and n != "none" or key_code(n) is not None) for n in names):
            return None
        steps.append((names, int(bits[1])))
    return steps


STANDARD = ["A", "B", "X", "Y", "LB", "RB", "VIEW", "MENU", "HOME", "LS", "RS",
            "DUP", "DDOWN", "DLEFT", "DRIGHT"]
EXTRA_BUTTONS = ["PADDLE_L1", "PADDLE_L2", "PADDLE_R1", "PADDLE_R2", "SAX_L", "SAX_R",
                 "G1", "G2", "G3", "G4", "G5", "PROFILE"]
# Buttons of other makes an older Buff could drive (Share, touchpad, swipes): skipped
# quietly in an older settings file, and gone from it the next time it's saved
RETIRED_BUTTONS = {"SHARE", "TOUCH_L", "TOUCH_C", "TOUCH_R",
                   "SWIPE_LEFT", "SWIPE_RIGHT", "SWIPE_UP", "SWIPE_DOWN"}
# What the controller does by itself with an extra button Buff leaves alone ("none")
OWN_JOBS = {"G2": "headset volume down", "G3": "headset volume up", "G4": "headset mute",
            "G5": "eco mode"}


def none_label(button: str, menu_button: str = "none", history_button: str = "none") -> str:
    """How "none" reads for an extra button: what it really does then."""
    if button != "none" and button == menu_button:
        return "Opens the Quick Menu Overlay"
    if button != "none" and button == history_button:
        return "Shows the button history"
    if button in OWN_JOBS:
        return f"Its own job: {OWN_JOBS[button]}"
    return "Nothing"


MENU_POSITIONS = ("top_left", "top", "top_right", "left", "center", "right",
                  "bottom_left", "bottom", "bottom_right", "custom")
MENU_SIZES = {"small": 0.85, "normal": 1.0, "large": 1.25}
MENU_PAGES = ("main", "sound", "sticks", "controller")
# Quick menu rows of the gyro page an older Buff had (for other makes): dropped on load
RETIRED_ROWS = {"go:gyro", "gyro_mode", "gyro_button", "gyro_speed", "gyro_invert_x", "gyro_invert_y"}
# Settings only the all-games file decides, changed straight away from the Quick Menu
# Overlay page: saving a page of settings keeps them as they are on disk
GLOBAL_FIELDS = ("menu_button", "history_button", "popups", "menu_light", "menu_position",
                 "menu_x", "menu_y", "menu_size", "menu_opacity", "menu_accent", "menu_close",
                 "menu_hidden", "menu_order", "history_rows", "history_seconds",
                 "history_position", "history_x", "history_y", "history_size",
                 "history_opacity", "history_right_stick", "history_timing")
HOME_HOLD = "HOME_HOLD"  # the Guide / PS button, held: for pads with no spare button
HOME_HOLD_S = 0.5  # how long: longer than a tap-hold, so Steam's Guide presses stay quick
AUTO_MENU = "auto"
OVERLAY_KEYS = ("HOME", "VIEW", "MENU", *(b for b in EXTRA_BUTTONS if b != "PROFILE"))
MENU_BUTTONS = (AUTO_MENU, "none", *OVERLAY_KEYS, *(b + "_HOLD" for b in OVERLAY_KEYS))


def overlay_key(choice: str) -> str:
    return choice.removesuffix("_HOLD")


def same_shortcut(menu: str, history: str) -> bool:
    return menu not in (AUTO_MENU, "none") and overlay_key(menu) == overlay_key(history)


DEFAULT_TEXT = """\
# Buff settings. Changes apply within a second, even mid-game.
# Every value here is the default: the pad behaves exactly like the hardware.

[sticks]
deadzone = 0.0       # 0-0.5: ignore this much movement around the centre
outer = 1.0          # 0.5-1: reach full tilt at this much of the way out
curve = 1.0          # 1 = straight; above 1 = finer control near the centre
x_speed = 1.0        # 0.25-2: left/right sensitivity. Below 1 is slower near the centre (a full push is still full); above 1 reaches full speed sooner
y_speed = 1.0        # 0.25-2: up/down sensitivity, the same way
anti_deadzone = 0.0  # 0-0.4: push past the game's own dead zone so the slightest movement counts
swap = false         # true = the sticks swap places (left stick moves, right stick aims)

[right_stick]
same = true          # true = the right stick uses the [sticks] values above
deadzone = 0.0       # used when same = false
outer = 1.0
curve = 1.0
x_speed = 1.0
y_speed = 1.0
anti_deadzone = 0.0

[triggers]
start = 0.0          # 0-0.9: how far you pull before the trigger starts to register
end = 1.0            # 0.1-1: how far you pull to reach full
hair = false         # true = hair triggers: the slightest pull counts as a full pull

[rumble]
strength = 1.0       # 0-5: scale games' rumble (0 = off, 2 = twice as strong; full stays full)
min_ms = 0           # 0-300: stretch shorter rumbles to this many milliseconds (motors need spin-up time)
keep_eco_off = true  # eco mode silences rumble; G5 toggles it. true = Buff switches it back off
heavy = 1.0          # 0-2: the big, low motor on top of strength (thuds, explosions)
light = 1.0          # 0-2: the small, fast motor on top of strength (buzzes, engines)

[lights]
# The light along the G-key strip.
mode = "controller"  # "controller" (its own lighting; a copy of its rainbow while G2-G4 have other jobs), "rainbow", "colour", "player", "rumble" (pulses with the game's rumble), "battery" (green to red), or "off"
colour = "#4fc3f7"   # for mode = "colour"
brightness = 1.0     # 0-1
dim_idle = 0         # minutes without input before the light dims to a glow (0 = never)
dim_low_battery = true  # dim the light when the battery is low (20% or less, not charging)
indicators = true    # the light flashes red while the mic is muted, glows green while push to talk is held, blinks red while recording a macro

[audio]
# The headset plugged into the controller.
switch_to_headset = false  # true = headset and mic become the computer's default while the controller is on
sidetone = -1        # hear your own voice: -1 = leave it as it is; 0 = off; 1-100 = on, this loud
sidetone_via = "controller"  # "controller" (its own, no delay), "buff" (filtered) or "raw" (unfiltered mic)
eq = false           # true = the headset's sound goes through Buff's equalizer
eq_bands = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0]  # dB, -12 to 12: 31, 62, 125, 250, 500 Hz, 1, 2, 4, 8, 16 kHz
surround = false     # true = virtual 7.1 surround in the headphones
night = false        # true = night mode: loud parts quieter, quiet parts louder (needs swh-plugins)
mic_sensitivity = 0.5 # 0-1, higher lets quieter speech through the noise filter
noise_filter = false # true = clean background noise off the mic (needs noise-suppression-for-voice)
voice = "off"        # voice changer: off, deep, high, chipmunk, robot, radio, monster, alien, custom
voice_pitch = 1      # the "custom" voice's pitch: 0.5 (an octave down) to 2 (an octave up)
volume = -1          # headset volume for these settings (a game's profile): -1 = leave it; 0-150 (over 100 boosts)
mic_level = -1       # mic level for these settings: -1 = leave it; 0-300 (over 100 boosts)

[quick_menu]
# A button that opens Buff's quick menu over the game, in every game. Only the
# all-games settings file's choice counts. "auto" chooses per controller. Or "HOME_HOLD", "none", "G1"-"G5" or a paddle or side button.
button = "auto"
history_button = "auto"  # a button that shows the buttons you press over the game (for practising combos)
popups = true        # show battery, profile and connection news over the game
menu_light = true    # the controller's light turns amber while the quick menu is open
position = "top_right" # where the quick menu shows: "top_left", "top", "top_right", "left",
                     # "center", "right", "bottom_left", "bottom", "bottom_right" or "custom"
x = 1.0              # for "custom": 0 = left edge, 1 = right edge
y = 0.0              # for "custom": 0 = top, 1 = bottom
size = "normal"      # "small", "normal" or "large"
opacity = 0.94       # how solid its background is: 0.5 (see-through) to 1 (solid)
accent = "#4c9aff"   # its highlight colour
close_after = 30     # seconds without a press before it closes by itself (0 = never)
hidden = []          # rows left out of the quick menu
order_main = []      # the rows of each page in your order ([] = Buff's order)
order_sound = []
order_sticks = []
order_controller = []
history_rows = 12    # button history: how many rows it keeps (4-30)
history_seconds = 6  # how long each row stays before fading (2-60)
history_position = "left" # where it shows (the same choices as position)
history_x = 0.0      # for "custom"
history_y = 0.5
history_size = "normal"
history_opacity = 0.8
history_right_stick = false # show the right stick's direction too
history_timing = true # show the time between presses

[power]
# The controller's own sleep timer: wireless, it switches itself off after this long unused.
sleep = -1           # -1 = leave it as the controller has it; 0 = never; 1-60 minutes

[turbo]
# Pad buttons that repeat while you hold them, e.g. ["RT", "A"].
buttons = []
rate = 10            # 2-30 presses a second

[toggle]
# Pad buttons that latch: press once to hold, press again to let go, e.g. ["LS", "LT"].
buttons = []

[macros]
# A macro is a list of steps, each some buttons held for some milliseconds, e.g.
#   1 = "A 60, B 60, X+Y 120, key:F5 50"
# Set an extra button to "macro:1" (or 2, 3) and pressing it plays the steps once.
1 = ""
2 = ""
3 = ""

[desktop]
# Desktop mode (Player + G4 turns it on and off): left stick moves the mouse, right
# stick scrolls, A / RT click, B right-clicks, X middle-clicks, the d-pad is the arrow
# keys, Menu is Enter and View is Escape. Games get no input while it's on.
speed = 1.0          # 0.2-3: how fast the pointer moves

[shift]
# Hold this button for a second layout: while it's held, the buttons listed under
# [shift_buttons] (at the end) do something else. It does nothing else itself.
button = "none"      # e.g. "PADDLE_L1"

[sniper]
# Hold this button to slow a stick down for precise aiming.
button = "none"      # e.g. "PADDLE_R1"
speed = 0.4          # 0.1-0.9: how much of its normal speed the stick keeps
stick = "right"      # "right", "left" or "both"

[keyboard_mode]
# For games without controller support: the left stick presses W A S D, the right stick
# moves the mouse to look around, RT clicks and LT right-clicks. Set buttons to keys
# in the button settings below (e.g.  A = "key:SPACE").
enabled = false
look_speed = 1.0     # 0.2-3: how fast the right stick turns the view

[hold]
# Extra buttons can do something else when held for a quarter of a second or more: a
# quick tap does what the button is set to below, a hold does this instead.
PADDLE_L1 = "none"
PADDLE_L2 = "none"
PADDLE_R1 = "none"
PADDLE_R2 = "none"
SAX_L = "none"
SAX_R = "none"
G1 = "none"
G2 = "none"
G3 = "none"
G4 = "none"
G5 = "none"
PROFILE = "none"

# What each extra button does. Choices: a pad button
#   A B X Y LB RB VIEW MENU HOME LS RS DUP DDOWN DLEFT DRIGHT LT RT none
# or a keyboard key, written "key:" plus its Linux name: "key:R", "key:LEFTSHIFT", "key:F5"
# or a macro: "macro:1", "macro:2", "macro:3"
# The Player button also works as a shift: hold it and press G1 to follow the running
# game's profile, G2 / G3 for the previous / next profile, G4 for desktop mode.
[buttons]
PADDLE_L1 = "none"
PADDLE_L2 = "none"
PADDLE_R1 = "none"
PADDLE_R2 = "none"
SAX_L = "none"
SAX_R = "none"
G1 = "none"
G2 = "none"
G3 = "none"
G4 = "none"
G5 = "none"
PROFILE = "none"
# The main buttons can be changed here too, e.g.  A = "B"

# While the [shift] button is held: what buttons do instead, e.g.  A = "key:F5"
[shift_buttons]
"""


@dataclass
class Config:
    deadzone: float = 0.0
    outer: float = 1.0
    curve: float = 1.0
    t_start: float = 0.0
    t_end: float = 1.0
    rumble: float = 1.0
    min_ms: int = 0
    keep_eco_off: bool = True
    hair: bool = False
    turbo: list[str] = field(default_factory=list)
    turbo_rate: float = 10.0
    toggle: list[str] = field(default_factory=list)
    right_same: bool = True
    swap_sticks: bool = False
    shift_button: str = "none"
    shift_buttons: dict[str, str] = field(default_factory=dict)
    sniper_button: str = "none"
    sniper_speed: float = 0.4
    sniper_stick: str = "right"
    r_deadzone: float = 0.0
    r_outer: float = 1.0
    r_curve: float = 1.0
    x_speed: float = 1.0
    y_speed: float = 1.0
    r_x_speed: float = 1.0
    r_y_speed: float = 1.0
    anti: float = 0.0
    r_anti: float = 0.0
    rumble_heavy: float = 1.0
    rumble_light: float = 1.0
    kbm: bool = False
    look_speed: float = 1.0
    hold: dict[str, str] = field(default_factory=dict)
    double: dict[str, str] = field(default_factory=dict)
    flick: bool = False
    turn_pixels: int = 2400
    macros: dict[str, str] = field(default_factory=dict)
    mouse_speed: float = 1.0
    light_mode: str = "controller"
    light_colour: str = "#4fc3f7"
    light_brightness: float = 1.0
    dim_idle: float = 0.0
    dim_low_battery: bool = True
    indicators: bool = True
    sleep: int = -1
    menu_button: str = AUTO_MENU
    history_button: str = AUTO_MENU
    popups: bool = True
    menu_light: bool = True
    menu_position: str = "top_right"
    menu_x: float = 1.0
    menu_y: float = 0.0
    menu_size: str = "normal"
    menu_opacity: float = 0.94
    menu_accent: str = "#4c9aff"
    menu_close: int = 30
    menu_hidden: list = field(default_factory=list)
    menu_order: dict = field(default_factory=dict)
    history_rows: int = 12
    history_seconds: float = 6.0
    history_position: str = "left"
    history_x: float = 0.0
    history_y: float = 0.5
    history_size: str = "normal"
    history_opacity: float = 0.8
    history_right_stick: bool = False
    history_timing: bool = True
    volume: int = -1
    mic_level: int = -1
    switch_audio: bool = False
    sidetone: int = -1
    sidetone_via: str = "controller"
    eq: bool = False
    eq_bands: list = field(default_factory=lambda: [0.0] * 10)
    surround: bool = False
    night: bool = False
    chat_mic: bool = False
    noise_filter: bool = False
    mic_sensitivity: float = 0.5
    voice: str = "off"
    voice_pitch: float = 1.0
    buttons: dict[str, str] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)


def _num(section: dict, key: str, default: float, lo: float, hi: float, problems: list) -> float:
    v = section.get(key, default)
    if not isinstance(v, (int, float)) or not lo <= v <= hi:
        problems.append(f"{key} = {v!r} is outside {lo}-{hi}; using {default}")
        return default
    return float(v)


def load(path: Path = CONFIG_PATH) -> Config:
    if not path.exists():
        if path.parent.name == "profiles":  # a profile that has gone: never recreate it blank
            return Config()
        try:
            write_file(path, DEFAULT_TEXT)
        except OSError as e:
            return Config(problems=[f"couldn't create {path}: {e}; using defaults"])
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:  # (ValueError: not text, or not valid TOML)
        return Config(problems=[f"couldn't read {path}: {e}; using defaults"])
    try:
        return _from_raw(raw)
    except Exception as e:  # noqa: BLE001 - a settings file mustn't stop Buff
        return Config(problems=[f"couldn't understand {path} ({e}); using defaults"])


SECTIONS = ("double", "flick", "audio", "buttons", "desktop", "hold", "keyboard_mode", "lights", "macros", "power",
            "quick_menu", "right_stick", "rumble", "shift_buttons", "sniper", "sticks", "toggle",
            "triggers", "turbo")


def _from_raw(raw: dict) -> Config:
    c = Config()
    for name in SECTIONS:  # a section written as a plain value ("buttons = 3")
        if name in raw and not isinstance(raw[name], dict):
            c.problems.append(f"[{name}] must be a section; ignored")
            raw[name] = {}
    s, t, b = raw.get("sticks", {}), raw.get("triggers", {}), raw.get("buttons", {})
    c.deadzone = _num(s, "deadzone", 0.0, 0.0, 0.5, c.problems)
    c.x_speed = _num(s, "x_speed", 1.0, 0.25, 2.0, c.problems)
    c.y_speed = _num(s, "y_speed", 1.0, 0.25, 2.0, c.problems)
    c.anti = _num(s, "anti_deadzone", 0.0, 0.0, 0.4, c.problems)
    c.outer = _num(s, "outer", 1.0, 0.5, 1.0, c.problems)
    c.curve = _num(s, "curve", 1.0, 0.3, 3.0, c.problems)
    c.t_start = _num(t, "start", 0.0, 0.0, 0.9, c.problems)
    c.t_end = _num(t, "end", 1.0, 0.1, 1.0, c.problems)
    r = raw.get("rumble", {})
    c.rumble = _num(r, "strength", 1.0, 0.0, 5.0, c.problems)
    c.min_ms = int(_num(r, "min_ms", 0, 0, 300, c.problems))
    hair = t.get("hair", False)
    if isinstance(hair, bool):
        c.hair = hair
    else:
        c.problems.append(f"triggers: hair = {hair!r} must be true or false")
    tb = raw.get("turbo", {})
    turbo = tb.get("buttons", [])
    if isinstance(turbo, list) and all(x in TURBO_ABLE for x in turbo):
        c.turbo = list(turbo)
    else:
        c.problems.append(f"turbo: buttons = {turbo!r}: use names from {', '.join(TURBO_ABLE)}")
    c.turbo_rate = _num(tb, "rate", 10, 2, 30, c.problems)
    tg = raw.get("toggle", {}).get("buttons", [])
    if isinstance(tg, list) and all(x in TURBO_ABLE for x in tg):
        c.toggle = list(tg)
    else:
        c.problems.append(f"toggle: buttons = {tg!r}: use names from {', '.join(TURBO_ABLE)}")
    swap = s.get("swap", False)
    c.swap_sticks = swap if isinstance(swap, bool) else False
    holdable = set(EXTRA_BUTTONS) | set(STANDARD) | {"none"}
    for section, attr in (("shift", "shift_button"), ("sniper", "sniper_button")):
        v = raw.get(section, {}).get("button", "none")
        if v in holdable:
            setattr(c, attr, v)
        else:
            c.problems.append(f"{section}: button = {v!r} isn't a button; ignoring it")
    sn = raw.get("sniper", {})
    c.sniper_speed = _num(sn, "speed", 0.4, 0.1, 0.9, c.problems)
    stick_choice = sn.get("stick", "right")
    c.sniper_stick = stick_choice if stick_choice in ("right", "left", "both") else "right"
    for name, target in raw.get("shift_buttons", {}).items():
        if name in RETIRED_BUTTONS:
            continue
        if name not in holdable - {"none"} or not isinstance(target, str) or not is_target(target):
            c.problems.append(f"shift_buttons: {name} = {target!r} isn't a choice; ignoring it")
        else:
            c.shift_buttons[name] = target
    rs = raw.get("right_stick", {})
    same = rs.get("same", True)
    c.right_same = same if isinstance(same, bool) else True
    c.r_deadzone = _num(rs, "deadzone", 0.0, 0.0, 0.5, c.problems)
    c.r_outer = _num(rs, "outer", 1.0, 0.5, 1.0, c.problems)
    c.r_curve = _num(rs, "curve", 1.0, 0.3, 3.0, c.problems)
    c.r_x_speed = _num(rs, "x_speed", 1.0, 0.25, 2.0, c.problems)
    c.r_y_speed = _num(rs, "y_speed", 1.0, 0.25, 2.0, c.problems)
    c.r_anti = _num(rs, "anti_deadzone", 0.0, 0.0, 0.4, c.problems)
    mc = raw.get("macros", {})
    for m in MACROS:
        text = mc.get(m, "")
        if isinstance(text, str) and parse_macro(text) is not None:
            c.macros[m] = text
        else:
            c.problems.append(f"macros: {m} = {text!r} isn't like \"A 60, B+X 120\"")
    c.mouse_speed = _num(raw.get("desktop", {}), "speed", 1.0, 0.2, 3.0, c.problems)
    lt = raw.get("lights", {})
    mode = lt.get("mode", "controller")
    if mode in LIGHT_MODES:
        c.light_mode = mode
    else:
        c.problems.append(f"lights: mode = {mode!r} isn't a choice; using \"controller\"")
    colour = lt.get("colour", "#4fc3f7")
    if isinstance(colour, str) and parse_colour(colour) is not None:
        c.light_colour = colour.lower()
    else:
        c.problems.append(f"lights: colour = {colour!r} isn't like \"#ff8800\"; ignoring it")
    c.light_brightness = _num(lt, "brightness", 1.0, 0.0, 1.0, c.problems)
    c.dim_idle = _num(lt, "dim_idle", 0.0, 0.0, 9.0, c.problems)
    c.sleep = int(_num(raw.get("power", {}), "sleep", -1, -1, 60, c.problems))
    hb = raw.get("quick_menu", {}).get("history_button", AUTO_MENU)
    if hb in MENU_BUTTONS:
        c.history_button = hb
    mb = raw.get("quick_menu", {}).get("button", AUTO_MENU)
    if mb in MENU_BUTTONS:
        c.menu_button = mb
    elif isinstance(mb, str) and mb.removesuffix("_HOLD") in RETIRED_BUTTONS:
        pass  # an older Buff's touchpad or Share choice: back to automatic
    else:
        c.problems.append(f"[quick_menu] button: {mb!r} isn't one of the extra buttons")
    for key in ("popups", "menu_light"):
        v = raw.get("quick_menu", {}).get(key, True)
        setattr(c, key, v if isinstance(v, bool) else True)
    qm = raw.get("quick_menu", {})
    if qm.get("position") in MENU_POSITIONS:
        c.menu_position = qm["position"]
    c.menu_x = _num(qm, "x", 1.0, 0.0, 1.0, c.problems)
    c.menu_y = _num(qm, "y", 0.0, 0.0, 1.0, c.problems)
    if qm.get("size") in MENU_SIZES:
        c.menu_size = qm["size"]
    c.menu_opacity = _num(qm, "opacity", 0.94, 0.5, 1.0, c.problems)
    if isinstance(qm.get("accent"), str) and parse_colour(qm["accent"]) is not None:
        c.menu_accent = qm["accent"].lower()
    c.menu_close = int(_num(qm, "close_after", 30, 0, 600, c.problems))
    names = lambda v: [x for x in v if isinstance(x, str)] if isinstance(v, list) else []
    c.menu_hidden = [x for x in names(qm.get("hidden", [])) if x not in RETIRED_ROWS]
    c.menu_order = {page: names(qm.get("order_" + page)) for page in MENU_PAGES
                    if names(qm.get("order_" + page))}
    c.history_rows = int(_num(qm, "history_rows", 12, 4, 30, c.problems))
    c.history_seconds = _num(qm, "history_seconds", 6, 2, 60, c.problems)
    if qm.get("history_position") in MENU_POSITIONS:
        c.history_position = qm["history_position"]
    c.history_x = _num(qm, "history_x", 0.0, 0.0, 1.0, c.problems)
    c.history_y = _num(qm, "history_y", 0.5, 0.0, 1.0, c.problems)
    if qm.get("history_size") in MENU_SIZES:
        c.history_size = qm["history_size"]
    c.history_opacity = _num(qm, "history_opacity", 0.8, 0.3, 1.0, c.problems)
    for key in ("history_right_stick", "history_timing"):
        v = qm.get(key, key == "history_timing")
        setattr(c, key, v if isinstance(v, bool) else key == "history_timing")
    au = raw.get("audio", {})
    v = au.get("voice", "off")
    if v in VOICES:
        c.voice = v
    else:
        c.problems.append(f"[audio] voice: {v!r} isn't one of {', '.join(VOICES)}")
    c.mic_sensitivity = _num(au, "mic_sensitivity", 0.5, 0, 1, c.problems)
    c.voice_pitch = _num(au, "voice_pitch", 1.0, 0.5, 2.0, c.problems)
    c.volume = int(_num(au, "volume", -1, -1, PLAYBACK_MAX, c.problems))
    c.mic_level = int(_num(au, "mic_level", -1, -1, 300, c.problems))
    sw = au.get("switch_to_headset", False)
    c.switch_audio = sw if isinstance(sw, bool) else False
    c.sidetone = int(_num(au, "sidetone", -1, -1, 100, c.problems))
    on = au.get("eq", False)
    c.eq = on if isinstance(on, bool) else False
    for key in ("surround", "night", "noise_filter", "chat_mic"):
        v = au.get(key, False)
        setattr(c, key, v if isinstance(v, bool) else False)
    bands = au.get("eq_bands", [0] * 10)
    if isinstance(bands, list) and len(bands) == 10 and all(
            isinstance(b, (int, float)) and not isinstance(b, bool) and -12 <= b <= 12 for b in bands):
        c.eq_bands = [float(b) for b in bands]
    else:
        c.problems.append("[audio] eq_bands: needs 10 numbers from -12 to 12")
    via = au.get("sidetone_via", "controller")
    if via in ("controller", "buff", "raw"):
        c.sidetone_via = via
    else:
        c.problems.append(f"[audio] sidetone_via: {via!r} must be controller, buff or raw")
    dl = lt.get("dim_low_battery", True)
    c.dim_low_battery = dl if isinstance(dl, bool) else True
    ind = lt.get("indicators", True)
    c.indicators = ind if isinstance(ind, bool) else True
    eco = r.get("keep_eco_off", True)
    if isinstance(eco, bool):
        c.keep_eco_off = eco
    else:
        c.problems.append(f"keep_eco_off = {eco!r} must be true or false; using true")
    for prefix, section in (("", "sticks"), ("r_", "right_stick")):
        if getattr(c, prefix + "outer") <= getattr(c, prefix + "deadzone"):
            c.problems.append(f"{section}: outer must exceed deadzone; using outer = 1")
            setattr(c, prefix + "outer", 1.0)
    if c.t_end <= c.t_start:
        c.problems.append("triggers: end must be above start; using 0 and 1")
        c.t_start, c.t_end = 0.0, 1.0
    c.rumble_heavy = _num(r, "heavy", 1.0, 0.0, 2.0, c.problems)
    c.rumble_light = _num(r, "light", 1.0, 0.0, 2.0, c.problems)
    km = raw.get("keyboard_mode", {})
    on = km.get("enabled", False)
    c.kbm = on if isinstance(on, bool) else False
    c.look_speed = _num(km, "look_speed", 1.0, 0.2, 3.0, c.problems)
    flick = raw.get("flick", {})
    c.flick = flick.get("enabled") is True
    c.turn_pixels = int(_num(flick, "turn_pixels", 2400, 100, 30000, c.problems))
    for action in ("hold", "double"):
        for name, target in raw.get(action, {}).items():
            if name in RETIRED_BUTTONS:
                continue
            if name not in EXTRA_BUTTONS:
                c.problems.append(f"{action}: unknown button {name!r}")
            elif not isinstance(target, str) or not is_target(target):
                c.problems.append(f"{action}: {name} = {target!r} isn't a choice; ignoring it")
            elif target != "none":
                getattr(c, action)[name] = target
    for name, target in b.items():
        if name in RETIRED_BUTTONS:
            continue
        if name not in EXTRA_BUTTONS and name not in STANDARD:
            c.problems.append(f"buttons: unknown button {name!r}")
        elif not isinstance(target, str) or not is_target(target):
            c.problems.append(f"buttons: {name} = {target!r} isn't a choice; ignoring it")
        else:
            c.buttons[name] = target
    return c


ANTI_FLOOR = 0.04  # the least dead zone kept while an anti-dead zone is on


def stick(x: int, y: int, c: Config, right: bool = False) -> tuple[int, int]:
    """Radial dead zone, outer edge and curve, then left/right and up/down speed, on raw
    -32768..32767 values."""
    if right and not c.right_same:
        dz, outer, curve = c.r_deadzone, c.r_outer, c.r_curve
        xs, ys, anti = c.r_x_speed, c.r_y_speed, c.r_anti
    else:
        dz, outer, curve = c.deadzone, c.outer, c.curve
        xs, ys, anti = c.x_speed, c.y_speed, c.anti
    if outer <= dz:
        outer = 1.0
    if anti > 0:
        dz = max(dz, ANTI_FLOOR)  # or the stick's own resting wobble would be boosted into drift
    if dz == 0 and outer == 1 and curve == 1:
        if xs == 1 and ys == 1:
            return x, y  # untouched: keeps the stick's own square corners
        m = min(1.0, math.hypot(x, y) / 32767)  # (past 1 in the corners: kept as they are)
        if m == 0:
            return 0, 0
        return _clamp16(x * speed(m, xs) / m), _clamp16(y * speed(m, ys) / m)
    fx, fy = x / 32767, y / 32767
    mag = math.hypot(fx, fy)
    if mag == 0:
        return 0, 0
    if mag <= dz:
        return 0, 0
    scaled = (min(mag, outer) - dz) / (outer - dz)
    scaled = min(1.0, scaled) ** curve
    scaled = anti + (1 - anti) * scaled
    k = scaled / mag
    # Each direction's speed is worked out from how far the stick is pushed overall, not
    # along that direction alone, so a push keeps its direction (a wheel menu picks what
    # it points at) and a full push is full tilt whatever the speeds.
    sx, sy = (speed(scaled, s) / scaled if scaled else 0.0 for s in (xs, ys))
    return _clamp16(fx * k * sx * 32767), _clamp16(fy * k * sy * 32767)


def speed(v: float, s: float) -> float:
    """One direction's speed on a -1..1 value. Above 1: full tilt with a smaller push.
    Below 1: slower near the centre, but a full push still reaches full tilt (a cap
    left wheel menus that select at the edge, like Red Dead Redemption 2's, unusable)."""
    if s >= 1:
        return max(-1.0, min(1.0, v * s))
    v = max(-1.0, min(1.0, v))
    return v * (s + (1 - s) * v * v)


def _clamp16(v: float) -> int:
    return max(-32768, min(32767, round(v)))


def trigger(v: int, c: Config) -> float:
    """0-1023 raw to 0-1 after the start and end points."""
    share = v / 1023
    if c.hair:  # the slightest pull is a full pull
        return 1.0 if share > max(c.t_start, 0.03) else 0.0
    if share <= c.t_start:
        return 0.0
    return min(1.0, (share - c.t_start) / (c.t_end - c.t_start))


HOLD_S = 0.25  # a press this long or longer is a hold
TAP_S = 0.08   # how long a tap's press lasts


class TapHold:
    """Buttons with a [hold] action: a quick tap does the button's normal job (for a
    moment, on release), a hold does the hold action for as long as it's held."""

    def __init__(self) -> None:
        self.since: dict[str, float] = {}
        self.taps: dict[str, float] = {}
        self.pending: dict[str, float] = {}
        self.second: set[str] = set()
        self.fired: dict[str, float] = {}

    def apply(self, pressed: set[str], c: Config, now: float) -> tuple[set[str], set[str]]:
        """-> (buttons to treat as pressed, extra outputs from holds)."""
        timed = c.hold.keys() | c.double.keys()
        self.taps = {n: t for n, t in self.taps.items() if now < t}
        self.fired = {n: t for n, t in self.fired.items() if now < t}
        for n, deadline in list(self.pending.items()):
            if now >= deadline:
                self.taps[n] = now + TAP_S
                del self.pending[n]
        for n in timed & pressed:
            if n not in self.since:
                self.since[n] = now
                if n in self.pending:
                    del self.pending[n]
                    self.second.add(n)
                    self.fired[n] = now + TAP_S
        normal = pressed - timed
        held = {c.double[n] for n in self.fired if n in c.double}
        for n, start in list(self.since.items()):
            if n in self.second:
                if n not in pressed:
                    self.second.remove(n)
                    del self.since[n]
                continue
            if n not in pressed:
                if now - start < HOLD_S:
                    if n in c.double:
                        self.pending[n] = now + HOLD_S
                    else:
                        self.taps[n] = now + TAP_S
                del self.since[n]
            elif now - start >= HOLD_S:
                if n in c.hold:
                    held.add(c.hold[n])
                else:
                    normal.add(n)
        return normal | set(self.taps), held

    @property
    def busy(self) -> bool:
        return bool(self.since or self.taps or self.pending or self.fired)


def outputs(pressed: set[str], c: Config) -> set[str]:
    """Which virtual-pad buttons are down, after the button settings (and the second
    layout, while the shift button is held)."""
    out = set()
    shifted = c.shift_button != "none" and c.shift_button in pressed
    for name in pressed:
        if name in (c.shift_button, c.sniper_button):
            continue  # holding these changes other things; they press nothing themselves
        target = c.buttons.get(name, name if name in STANDARD else "none")
        if shifted and name in c.shift_buttons:
            target = c.shift_buttons[name]
        if target != "none":
            out.add(target)
    return out


def sniper_on(pressed: set[str], c: Config) -> bool:
    return c.sniper_button != "none" and c.sniper_button in pressed


def sticks(lx: int, ly: int, rx: int, ry: int, pressed: set[str],
           c: Config) -> tuple[int, int, int, int]:
    """Both sticks as the game gets them: swapped if asked, shaped by the dead zone and
    curve settings, and slowed while the sniper button is held."""
    if c.swap_sticks:
        lx, ly, rx, ry = rx, ry, lx, ly
    lx, ly = stick(lx, ly, c)
    rx, ry = stick(rx, ry, c, right=True)
    if sniper_on(pressed, c):
        k = c.sniper_speed
        if c.sniper_stick in ("left", "both"):
            lx, ly = _clamp16(lx * k), _clamp16(ly * k)
        if c.sniper_stick in ("right", "both"):
            rx, ry = _clamp16(rx * k), _clamp16(ry * k)
    return lx, ly, rx, ry


LIGHT_MODES = ("controller", "rainbow", "colour", "player", "rumble", "battery", "off")
RAINBOW_PERIOD = 12.0  # s for the fading rainbow to go round once
OWN_JOB_KEYS = ("G2", "G3", "G4")  # their own jobs stop only in software mode


def stops_own_jobs(c: "Config") -> bool:
    """Whether G2-G4 have other jobs, so the controller must be kept in software mode, where
    it doesn't also change the headset volume for them."""
    return any(c.buttons.get(g, "none") != "none" or g in c.hold or g in c.double
               for g in OWN_JOB_KEYS)


def rainbow(now: float, k: float = 1.0) -> tuple[int, int, int]:
    """A slowly fading rainbow, like the controller's own lighting."""
    import colorsys
    h = round((now % RAINBOW_PERIOD) / RAINBOW_PERIOD * 144) / 144  # ~12 steps a second
    return tuple(round(v * 255 * k) for v in colorsys.hsv_to_rgb(h, 1.0, 1.0))
PLAYER_COLOURS = ((79, 195, 247), (235, 87, 87), (111, 207, 116), (242, 201, 76))  # 1-4


def parse_colour(text: str) -> tuple[int, int, int] | None:
    t = text.strip().lstrip("#")
    if len(t) != 6:
        return None
    try:
        return int(t[0:2], 16), int(t[2:4], 16), int(t[4:6], 16)
    except ValueError:
        return None


def keyboard_use(c: Config) -> list[str]:
    """Plain lines saying which buttons press keyboard keys, directly or in a macro (shown
    before importing someone else's settings)."""
    lines = []
    bindings = dict(c.buttons)
    for label, group in (("Hold", c.hold), ("Double tap", c.double), ("Shift", c.shift_buttons)):
        bindings.update({f"{label} {button}": target for button, target in group.items()})
    if c.flick:
        lines.append("Flick stick moves the mouse with the right stick")
    for button, target in sorted(bindings.items()):
        if key_code(target) is not None:
            lines.append(f"{button} presses the {target[len(KEY_PREFIX):].upper()} key")
        elif target.startswith("macro:"):
            m = target.split(":", 1)[1]
            steps = parse_macro(c.macros.get(m, "")) or []
            keys = sorted({n[len(KEY_PREFIX):].upper() for names, _ms in steps for n in names
                           if n.startswith(KEY_PREFIX)})
            if keys:
                lines.append(f"{button} plays macro {m}, which presses {', '.join(keys)}")
    return lines


DIM = 0.15  # how bright a dimmed light is, as a share of its set brightness


INDICATOR_COLOURS = {"muted": (255, 0, 0), "talking": (0, 255, 60), "recording": (255, 0, 0)}


def light_frame(base: tuple[int, int, int] | None, flags: set[str], now: float,
                leds: int = 9) -> list[tuple[int, int, int]] | None:
    """All the lights. The controller shows one colour on all of them (only the first
    slot counts), so signals take over the whole light: green while push to talk is held,
    blinking red while recording a macro, and a short red flash every 3 seconds while the
    mic is muted. None = no signals and no base (the controller's own lighting)."""
    if not flags and base is None:
        return None
    colour = base or (0, 0, 0)
    if "recording" in flags:
        colour = INDICATOR_COLOURS["recording"] if int(now * 2) % 2 == 0 else (0, 0, 0)
    elif "talking" in flags:
        colour = INDICATOR_COLOURS["talking"]
    elif "muted" in flags and now % 3 < 0.4:
        colour = INDICATOR_COLOURS["muted"]
    return [colour] * leds


def light_rgb(c: Config, player: int = 1, dim: bool = False,
              react: float = 0.0, battery: int | None = None,
              now: float = 0.0) -> tuple[int, int, int] | None:
    """The colour to show, or None to leave the controller's own lighting alone. dim: the
    battery-saving glow (idle or low battery). react: how hard the game is rumbling (0-1),
    for the "rumble" mode: a low glow of the colour that flares up, towards white, with it."""
    if c.light_mode == "battery":
        level = 50 if battery is None else max(0, min(100, battery))
        if level >= 50:  # green to yellow
            r, g, b = round(255 * (100 - level) / 50), 220, 40
        else:  # yellow to red
            r, g, b = 255, round(220 * max(0, level - 10) / 40), 40
        k = c.light_brightness * (DIM if dim else 1.0)
        return round(r * k), round(g * k), round(b * k)
    if c.light_mode == "rumble":
        r, g, b = parse_colour(c.light_colour) or (79, 195, 247)
        react = max(0.0, min(1.0, react))
        k = c.light_brightness * (0.15 + 0.85 * react) * (DIM if dim and react == 0 else 1.0)
        white = max(0.0, react - 0.6) / 0.4 * 0.6  # the hardest hits go towards white
        return tuple(round((x + (255 - x) * white) * k) for x in (r, g, b))
    if c.light_mode == "rainbow" or (c.light_mode == "controller" and stops_own_jobs(c)):
        # (the controller's own lighting, copied, when it must stay in software mode)
        return rainbow(now, c.light_brightness * (DIM if dim else 1.0))
    if c.light_mode == "controller":
        return None
    if c.light_mode == "off":
        return (0, 0, 0)
    if c.light_mode == "player":
        r, g, b = PLAYER_COLOURS[(player - 1) % len(PLAYER_COLOURS)]
    else:
        r, g, b = parse_colour(c.light_colour) or (79, 195, 247)
    k = c.light_brightness * (DIM if dim else 1.0)
    return round(r * k), round(g * k), round(b * k)


def dim_light(c: Config, idle_s: float, battery: int | None, on_power: bool) -> bool:
    """Whether the light should be dimmed to save battery."""
    if c.dim_idle and idle_s > c.dim_idle * 60:
        return True
    return c.dim_low_battery and battery is not None and battery <= 20 and not on_power


def save(c: Config, path: Path = CONFIG_PATH) -> Path:
    """Write the settings back, in the same commented layout as the default file."""
    write_file(path, render(c))
    return path


def write_file(path: Path, text: str) -> None:
    """Replace a settings file in one step: the driver, which reads it whenever it
    changes, never sees it empty or half written. Each writer has its own temporary file,
    so the app, the Quick Menu Overlay and the driver can save at the same moment."""
    import tempfile
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _quote(value: str) -> str:
    # JSON string escapes are valid in TOML basic strings. Escape DEL as well.
    return json.dumps(value, ensure_ascii=False).replace(chr(127), "\\u007f")


def render(c: Config) -> str:
    """The settings as text, in the same commented layout as the default file."""
    text = DEFAULT_TEXT
    for key, value in (("deadzone", c.deadzone), ("outer", c.outer), ("curve", c.curve),
                       ("x_speed", c.x_speed), ("y_speed", c.y_speed),
                       ("anti_deadzone", c.anti)):
        text = _swap(text, "[sticks]", key, f"{value:g}")
    for key, value in (("start", c.t_start), ("end", c.t_end)):
        text = _swap(text, "[triggers]", key, f"{value:g}")
    text = _swap(text, "[rumble]", "strength", f"{c.rumble:g}")
    text = _swap(text, "[rumble]", "min_ms", str(c.min_ms))
    text = _swap(text, "[rumble]", "keep_eco_off", "true" if c.keep_eco_off else "false")
    text = _swap(text, "[triggers]", "hair", "true" if c.hair else "false")
    text = _swap(text, "[turbo]", "buttons", "[" + ", ".join(f'"{b}"' for b in c.turbo) + "]")
    text = _swap(text, "[turbo]", "rate", f"{c.turbo_rate:g}")
    text = _swap(text, "[toggle]", "buttons", "[" + ", ".join(f'"{b}"' for b in c.toggle) + "]")
    text = _swap(text, "[right_stick]", "same", "true" if c.right_same else "false")
    for key, value in (("deadzone", c.r_deadzone), ("outer", c.r_outer), ("curve", c.r_curve),
                       ("x_speed", c.r_x_speed), ("y_speed", c.r_y_speed),
                       ("anti_deadzone", c.r_anti)):
        text = _swap(text, "[right_stick]", key, f"{value:g}")
    for m in MACROS:
        text = _swap(text, "[macros]", m, '"' + c.macros.get(m, "").replace('"', "") + '"')
    text = _swap(text, "[desktop]", "speed", f"{c.mouse_speed:g}")
    text = _swap(text, "[lights]", "mode", f'"{c.light_mode}"')
    text = _swap(text, "[lights]", "colour", f'"{c.light_colour}"')
    text = _swap(text, "[lights]", "brightness", f"{c.light_brightness:g}")
    text = _swap(text, "[lights]", "dim_idle", f"{c.dim_idle:g}")
    text = _swap(text, "[lights]", "dim_low_battery", "true" if c.dim_low_battery else "false")
    text = _swap(text, "[lights]", "indicators", "true" if c.indicators else "false")
    text = _swap(text, "[power]", "sleep", str(c.sleep))
    text = _swap(text, "[quick_menu]", "button", f'"{c.menu_button}"')
    text = _swap(text, "[quick_menu]", "history_button", f'"{c.history_button}"')
    for key in ("popups", "menu_light"):
        text = _swap(text, "[quick_menu]", key, "true" if getattr(c, key) else "false")
    text = _swap(text, "[quick_menu]", "position", f'"{c.menu_position}"')
    text = _swap(text, "[quick_menu]", "x", f"{c.menu_x:.4g}")
    text = _swap(text, "[quick_menu]", "y", f"{c.menu_y:.4g}")
    text = _swap(text, "[quick_menu]", "size", f'"{c.menu_size}"')
    text = _swap(text, "[quick_menu]", "opacity", f"{c.menu_opacity:g}")
    text = _swap(text, "[quick_menu]", "accent", f'"{c.menu_accent}"')
    text = _swap(text, "[quick_menu]", "close_after", str(c.menu_close))
    text = _swap(text, "[quick_menu]", "hidden", _list(c.menu_hidden))
    for page in MENU_PAGES:
        text = _swap(text, "[quick_menu]", "order_" + page, _list(c.menu_order.get(page, [])))
    text = _swap(text, "[quick_menu]", "history_rows", str(c.history_rows))
    text = _swap(text, "[quick_menu]", "history_seconds", f"{c.history_seconds:g}")
    text = _swap(text, "[quick_menu]", "history_position", f'"{c.history_position}"')
    text = _swap(text, "[quick_menu]", "history_x", f"{c.history_x:.4g}")
    text = _swap(text, "[quick_menu]", "history_y", f"{c.history_y:.4g}")
    text = _swap(text, "[quick_menu]", "history_size", f'"{c.history_size}"')
    text = _swap(text, "[quick_menu]", "history_opacity", f"{c.history_opacity:g}")
    for key in ("history_right_stick", "history_timing"):
        text = _swap(text, "[quick_menu]", key, "true" if getattr(c, key) else "false")
    text = _swap(text, "[audio]", "voice", f'"{c.voice}"')
    text = _swap(text, "[audio]", "mic_sensitivity", f"{c.mic_sensitivity:g}")
    text = _swap(text, "[audio]", "voice_pitch", f"{c.voice_pitch:g}")
    text = _swap(text, "[audio]", "volume", str(c.volume))
    text = _swap(text, "[audio]", "mic_level", str(c.mic_level))
    text = _swap(text, "[audio]", "switch_to_headset", "true" if c.switch_audio else "false")
    text = _swap(text, "[audio]", "sidetone", str(c.sidetone))
    text = _swap(text, "[audio]", "sidetone_via", f'"{c.sidetone_via}"')
    text = _swap(text, "[audio]", "eq", "true" if c.eq else "false")
    for key in ("surround", "night", "noise_filter", "chat_mic"):
        text = _swap(text, "[audio]", key, "true" if getattr(c, key) else "false")
    text = _swap(text, "[audio]", "eq_bands",
                 "[" + ", ".join(f"{b:g}" for b in c.eq_bands) + "]")
    for name in EXTRA_BUTTONS:
        text = _swap(text, "[buttons]", name, _quote(c.buttons.get(name, "none")))
        text = _swap(text, "[hold]", name, _quote(c.hold.get(name, "none")))
    text = _swap(text, "[rumble]", "heavy", f"{c.rumble_heavy:g}")
    text = _swap(text, "[rumble]", "light", f"{c.rumble_light:g}")
    text = _swap(text, "[keyboard_mode]", "enabled", "true" if c.kbm else "false")
    text = _swap(text, "[keyboard_mode]", "look_speed", f"{c.look_speed:g}")
    text = _swap(text, "[sticks]", "swap", "true" if c.swap_sticks else "false")
    text = _swap(text, "[shift]", "button", f'"{c.shift_button}"')
    text = _swap(text, "[sniper]", "button", f'"{c.sniper_button}"')
    text = _swap(text, "[sniper]", "speed", f"{c.sniper_speed:g}")
    text = _swap(text, "[sniper]", "stick", f'"{c.sniper_stick}"')
    extra = [f'{n} = {_quote(t)}' for n, t in c.buttons.items() if n in STANDARD and t != n]
    marker = "\n# While the [shift] button is held"
    if extra:
        text = text.replace(marker, "".join("\n" + line for line in extra) + marker, 1)
    text += "".join(f'{n} = {_quote(t)}\n' for n, t in c.shift_buttons.items())
    if c.double:
        text += "\n[double]\n" + "".join(f"{n} = {_quote(t)}\n" for n, t in c.double.items())
    if c.flick or c.turn_pixels != 2400:
        text += f"\n[flick]\nenabled = {str(c.flick).lower()}\nturn_pixels = {c.turn_pixels}\n"
    return text


def conflicts(c, reserved=()):
    """Report competing uses of a physical input, not intentional tap/hold pairs."""
    roles = {}
    def add(key, job):
        if key not in ("none", "auto", "always"):
            roles.setdefault(key, []).append(job)
    for key in reserved:
        add(key, "overlay shortcut")
    add(c.shift_button, "Shift")
    add(c.sniper_button, "Sniper")
    for key in sorted(set(c.buttons) | set(c.hold) | set(c.double)):
        if c.buttons.get(key, "none") not in ("none", key) or key in c.hold or key in c.double:
            add(key, "button mapping")
    warnings = [(k, " / ".join(jobs)) for k, jobs in roles.items() if len(jobs) > 1]
    for key in sorted(c.shift_buttons):
        if key == c.shift_button or key in reserved:
            warnings.append((key, "shifted action cannot be reached"))
    for key in sorted(set(c.toggle) & set(c.turbo)):
        warnings.append((key, "toggle and turbo both active"))
    for target in sorted(_bindings(c)):
        if target.startswith("macro:") and not c.macros.get(target[6:], "").strip():
            warnings.append((target, "empty macro"))
    return warnings


def _comment_at(line: str) -> int:
    """Where a line's comment starts: the first # outside quotes; -1 if none."""
    quote = ""
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == "#":
            return i
    return -1


def _list(items: list) -> str:
    return "[" + ", ".join(_quote(x) for x in items) + "]"


def _swap(text: str, section: str, key: str, value: str) -> str:
    head, _, body = text.partition(section)
    lines = body.split("\n")
    last = 0  # the section's last setting, for a key an older file doesn't have yet
    for i, line in enumerate(lines):
        if i and line.startswith("["):
            break
        if line.startswith(key + " ="):
            at = _comment_at(line)
            comment = line[at:] if at >= 0 else ""
            new = f"{key} = {value}"
            lines[i] = f"{new:<20} {comment}".rstrip() if comment else new
            return head + section + "\n".join(lines)
        if line.strip() and not line.startswith("#"):
            last = i
    lines.insert(last + 1, f"{key} = {value}")
    return head + section + "\n".join(lines)
