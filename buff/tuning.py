"""Settings: stick and trigger tuning, and what each extra button does.

Lives in ~/.config/buff/config.toml. A missing file or setting means the default,
and the defaults change nothing: the pad behaves exactly like the hardware.
"""

from __future__ import annotations

import math
try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # Python 3.10 (Ubuntu 22.04, Mint 21): the same thing, packaged
    import tomli as tomllib
from dataclasses import dataclass, field
from pathlib import Path

from buff.mapping import CONFIG_DIR

CONFIG_PATH = CONFIG_DIR / "config.toml"

# What a button can be set to do on the virtual Xbox pad.
TARGETS = {"A", "B", "X", "Y", "LB", "RB", "VIEW", "MENU", "HOME", "LS", "RS",
           "DUP", "DDOWN", "DLEFT", "DRIGHT", "LT", "RT", "none"}
KEY_PREFIX = "key:"  # e.g. "key:R", "key:LEFTSHIFT", "key:F5": a keyboard key


def key_code(target: str) -> int | None:
    """The Linux key code for a "key:NAME" target, or None if it isn't one."""
    if not target.startswith(KEY_PREFIX):
        return None
    from evdev import ecodes  # only needed for keyboard targets

    code = ecodes.ecodes.get("KEY_" + target[len(KEY_PREFIX):].upper())
    return code if isinstance(code, int) else None


def is_target(target: str) -> bool:
    return target in TARGETS or key_code(target) is not None


STANDARD = ["A", "B", "X", "Y", "LB", "RB", "VIEW", "MENU", "HOME", "LS", "RS",
            "DUP", "DDOWN", "DLEFT", "DRIGHT"]
EXTRA_BUTTONS = ["PADDLE_L1", "PADDLE_L2", "PADDLE_R1", "PADDLE_R2", "SAX_L", "SAX_R",
                 "G1", "G2", "G3", "G4", "G5", "PROFILE"]

DEFAULT_TEXT = """\
# Buff settings. Changes apply when the driver restarts.
# Every value here is the default: the pad behaves exactly like the hardware.

[sticks]
deadzone = 0.0       # 0-0.5: ignore this much movement around the centre
outer = 1.0          # 0.5-1: reach full tilt at this much of the way out
curve = 1.0          # 1 = straight; above 1 = finer control near the centre

[triggers]
start = 0.0          # 0-0.9: how far you pull before the trigger starts to register
end = 1.0            # 0.1-1: how far you pull to reach full

[rumble]
strength = 1.0       # 0-5: scale games' rumble (0 = off, 2 = twice as strong; full stays full)
min_ms = 0           # 0-300: stretch shorter rumbles to this many milliseconds (motors need spin-up time)
keep_eco_off = true  # eco mode silences rumble; G5 toggles it. true = Buff switches it back off

[lights]
# The light along the G-key strip.
mode = "controller"  # "controller" (its own lighting), "colour", or "off"
colour = "#4fc3f7"   # for mode = "colour"
brightness = 1.0     # 0-1

# What each extra button does. Choices: a pad button
#   A B X Y LB RB VIEW MENU HOME LS RS DUP DDOWN DLEFT DRIGHT LT RT none
# or a keyboard key, written "key:" plus its Linux name: "key:R", "key:LEFTSHIFT", "key:F5"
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
    light_mode: str = "controller"
    light_colour: str = "#4fc3f7"
    light_brightness: float = 1.0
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
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(DEFAULT_TEXT)
    try:
        raw = tomllib.loads(path.read_text())
    except (OSError, tomllib.TOMLDecodeError) as e:
        return Config(problems=[f"couldn't read {path}: {e}; using defaults"])
    c = Config()
    s, t, b = raw.get("sticks", {}), raw.get("triggers", {}), raw.get("buttons", {})
    c.deadzone = _num(s, "deadzone", 0.0, 0.0, 0.5, c.problems)
    c.outer = _num(s, "outer", 1.0, 0.5, 1.0, c.problems)
    c.curve = _num(s, "curve", 1.0, 0.3, 3.0, c.problems)
    c.t_start = _num(t, "start", 0.0, 0.0, 0.9, c.problems)
    c.t_end = _num(t, "end", 1.0, 0.1, 1.0, c.problems)
    r = raw.get("rumble", {})
    c.rumble = _num(r, "strength", 1.0, 0.0, 5.0, c.problems)
    c.min_ms = int(_num(r, "min_ms", 0, 0, 300, c.problems))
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
    eco = r.get("keep_eco_off", True)
    if isinstance(eco, bool):
        c.keep_eco_off = eco
    else:
        c.problems.append(f"keep_eco_off = {eco!r} must be true or false; using true")
    if c.t_end <= c.t_start:
        c.problems.append("triggers: end must be above start; using 0 and 1")
        c.t_start, c.t_end = 0.0, 1.0
    for name, target in b.items():
        if name not in EXTRA_BUTTONS and name not in STANDARD:
            c.problems.append(f"buttons: unknown button {name!r}")
        elif not isinstance(target, str) or not is_target(target):
            c.problems.append(f"buttons: {name} = {target!r} isn't a choice; ignoring it")
        else:
            c.buttons[name] = target
    return c


def stick(x: int, y: int, c: Config) -> tuple[int, int]:
    """Radial dead zone, outer edge and curve, on raw -32768..32767 values."""
    if c.deadzone == 0 and c.outer == 1 and c.curve == 1:
        return x, y  # untouched: keeps the stick's own square corners
    fx, fy = x / 32767, y / 32767
    mag = math.hypot(fx, fy)
    if mag == 0:
        return 0, 0
    if mag <= c.deadzone:
        return 0, 0
    scaled = (min(mag, c.outer) - c.deadzone) / (c.outer - c.deadzone)
    scaled = min(1.0, scaled) ** c.curve
    k = scaled / mag
    return _clamp16(fx * k * 32767), _clamp16(fy * k * 32767)


def _clamp16(v: float) -> int:
    return max(-32768, min(32767, round(v)))


def trigger(v: int, c: Config) -> float:
    """0-1023 raw to 0-1 after the start and end points."""
    share = v / 1023
    if share <= c.t_start:
        return 0.0
    return min(1.0, (share - c.t_start) / (c.t_end - c.t_start))


def outputs(pressed: set[str], c: Config) -> set[str]:
    """Which virtual-pad buttons are down, after the button settings."""
    out = set()
    for name in pressed:
        target = c.buttons.get(name, name if name in STANDARD else "none")
        if target != "none":
            out.add(target)
    return out


LIGHT_MODES = ("controller", "colour", "off")


def parse_colour(text: str) -> tuple[int, int, int] | None:
    t = text.strip().lstrip("#")
    if len(t) != 6:
        return None
    try:
        return int(t[0:2], 16), int(t[2:4], 16), int(t[4:6], 16)
    except ValueError:
        return None


def light_rgb(c: Config) -> tuple[int, int, int] | None:
    """The colour to show, or None to leave the controller's own lighting alone."""
    if c.light_mode == "controller":
        return None
    if c.light_mode == "off":
        return (0, 0, 0)
    r, g, b = parse_colour(c.light_colour) or (79, 195, 247)
    k = c.light_brightness
    return round(r * k), round(g * k), round(b * k)


def save(c: Config, path: Path = CONFIG_PATH) -> Path:
    """Write the settings back, in the same commented layout as the default file."""
    text = DEFAULT_TEXT
    for key, value in (("deadzone", c.deadzone), ("outer", c.outer), ("curve", c.curve)):
        text = _swap(text, "[sticks]", key, f"{value:g}")
    for key, value in (("start", c.t_start), ("end", c.t_end)):
        text = _swap(text, "[triggers]", key, f"{value:g}")
    text = _swap(text, "[rumble]", "strength", f"{c.rumble:g}")
    text = _swap(text, "[rumble]", "min_ms", str(c.min_ms))
    text = _swap(text, "[rumble]", "keep_eco_off", "true" if c.keep_eco_off else "false")
    text = _swap(text, "[lights]", "mode", f'"{c.light_mode}"')
    text = _swap(text, "[lights]", "colour", f'"{c.light_colour}"')
    text = _swap(text, "[lights]", "brightness", f"{c.light_brightness:g}")
    for name in EXTRA_BUTTONS:
        text = _swap(text, "[buttons]", name, f'"{c.buttons.get(name, "none")}"')
    extra = [f'{n} = "{t}"' for n, t in c.buttons.items() if n in STANDARD and t != n]
    if extra:
        text += "".join(line + "\n" for line in extra)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text)
    tmp.replace(path)
    return path


def _swap(text: str, section: str, key: str, value: str) -> str:
    head, _, body = text.partition(section)
    lines = body.split("\n")
    for i, line in enumerate(lines):
        if line.startswith(key + " ="):
            comment = line[line.index("#"):] if "#" in line else ""
            new = f"{key} = {value}"
            lines[i] = f"{new:<20} {comment}".rstrip() if comment else new
            break
    return head + section + "\n".join(lines)
