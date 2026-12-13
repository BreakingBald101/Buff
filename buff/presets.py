"""Ready-made settings: starter setups for kinds of game, and one-click layouts.

Each one fills in ordinary settings, so the app shows exactly what it changed and
everything can be adjusted afterwards. Nothing here is a hidden mode."""

from __future__ import annotations

import copy
from dataclasses import fields

from buff import tuning

PADDLES = ["PADDLE_L1", "PADDLE_L2", "PADDLE_R1", "PADDLE_R2"]  # P1 P2 P3 P4

# The game-feel settings a starter setup replaces. Lights, desktop mode, macros and
# the other personal choices are kept.
FEEL = ("deadzone", "outer", "curve", "anti", "x_speed", "y_speed",
        "r_deadzone", "r_outer", "r_curve", "r_anti", "r_x_speed", "r_y_speed", "right_same",
        "swap_sticks", "t_start", "t_end", "hair", "rumble", "min_ms", "rumble_heavy",
        "rumble_light", "kbm", "look_speed", "buttons", "hold", "turbo", "toggle",
        "shift_button", "shift_buttons", "sniper_button", "sniper_speed", "sniper_stick")

STICKS = {
    "default": {"same": True, "deadzone": 0.0, "outer": 1.0, "curve": 1.0, "x_speed": 1.0,
                "y_speed": 1.0, "anti": 0.0},
    "precise": {"same": False, "deadzone": 0.05, "outer": 0.95, "curve": 1.6, "x_speed": 1.0,
                "y_speed": 0.8, "anti": 0.1},
    "fast": {"same": False, "deadzone": 0.05, "outer": 0.9, "curve": 0.8, "x_speed": 1.3,
             "y_speed": 1.0, "anti": 0.15},
    "competitive": {"same": False, "deadzone": 0.03, "outer": 0.92, "curve": 1.0,
                    "x_speed": 1.0, "y_speed": 1.0, "anti": 0.2},
    "worn": {"same": True, "deadzone": 0.12, "outer": 0.88, "curve": 1.0, "x_speed": 1.0,
             "y_speed": 1.0, "anti": 0.0},
}

TRIGGERS = {
    "normal": {"t_start": 0.0, "t_end": 1.0, "hair": False},
    "short": {"t_start": 0.03, "t_end": 0.6, "hair": False},
    "hair": {"t_start": 0.0, "t_end": 1.0, "hair": True},
}

RUMBLE = {
    "subtle": {"rumble": 0.5, "min_ms": 0, "rumble_heavy": 0.7, "rumble_light": 1.0},
    "normal": {"rumble": 1.0, "min_ms": 0, "rumble_heavy": 1.0, "rumble_light": 1.0},
    "strong": {"rumble": 2.5, "min_ms": 80, "rumble_heavy": 1.2, "rumble_light": 1.2},
}

PADDLE_LAYOUTS = {
    # thumbs stay on the sticks: right paddles jump and crouch, left ones reload and swap
    "face": {"PADDLE_L1": "Y", "PADDLE_L2": "X", "PADDLE_R1": "A", "PADDLE_R2": "B"},
    "sticks": {"PADDLE_L1": "none", "PADDLE_L2": "LS", "PADDLE_R1": "RS", "PADDLE_R2": "none"},
    "clear": {p: "none" for p in PADDLES},
}

KBM_KEYS = {"A": "key:SPACE", "B": "key:LEFTCTRL", "X": "key:R", "Y": "key:Q", "LB": "key:G",
            "RB": "key:E", "LS": "key:LEFTSHIFT", "RS": "key:V", "MENU": "key:ESC",
            "VIEW": "key:TAB", "DUP": "key:1", "DRIGHT": "key:2", "DDOWN": "key:3", "DLEFT": "key:4"}


def sticks(c: tuning.Config, name: str) -> None:
    """Both sticks the same, or (for aiming presets) the right stick only."""
    p = STICKS[name]
    c.right_same = p["same"]
    keys = ("deadzone", "outer", "curve", "x_speed", "y_speed", "anti")
    if p["same"]:
        for k in keys:
            setattr(c, k, p[k])
            setattr(c, "r_" + k, p[k])
    else:
        for k in keys:
            setattr(c, "r_" + k, p[k])


def set_values(c: tuning.Config, values: dict) -> None:
    for k, v in values.items():
        setattr(c, k, v)


def paddles(c: tuning.Config, name: str) -> None:
    c.buttons = {**c.buttons, **PADDLE_LAYOUTS[name]}


STARTERS: dict[str, dict] = {
    "shooter": {
        "title": "Shooter",
        "about": "Hair triggers, precise aiming on the right stick, and the back paddles for "
                 "jump, crouch, reload and weapon swap, so your thumb never leaves the stick.",
    },
    "racing": {
        "title": "Racing",
        "about": "Smooth full-range triggers for throttle and brake, finer steering on the left "
                 "stick, the inner paddles to shift gears (X down, B up, as in Forza; change "
                 "them if your game differs), and stronger rumble.",
    },
    "action": {
        "title": "Action / Souls-like",
        "about": "Paddles for dodge, jump, heal and lock-on (B, A, X and a right stick click), "
                 "a little dead zone, and stronger rumble you can feel on every hit.",
    },
    "platformer": {
        "title": "Platformer / retro",
        "about": "Snappy, even stick response with a small dead zone, jump and attack on the "
                 "paddles, and normal triggers.",
    },
    "kbm": {
        "title": "Keyboard and mouse game",
        "about": "For games without controller support: keyboard and mouse mode, with the "
                 "buttons set to common game keys (Space to jump, R to reload, E to use...).",
    },
}


def starter(current: tuning.Config, name: str) -> tuning.Config:
    """A new Config: the starter setup's game feel, with everything personal kept."""
    base = tuning.Config()
    c = copy.deepcopy(current)
    for f in fields(tuning.Config):
        if f.name in FEEL:
            setattr(c, f.name, copy.deepcopy(getattr(base, f.name)))
    if name == "shooter":
        set_values(c, TRIGGERS["hair"])
        sticks(c, "precise")
        paddles(c, "face")
    elif name == "racing":
        set_values(c, {"t_start": 0.03, "t_end": 1.0, "hair": False})
        set_values(c, {"deadzone": 0.03, "curve": 1.4, "anti": 0.1, "right_same": False,
                       "r_deadzone": 0.05})
        set_values(c, RUMBLE["normal"] | {"rumble": 1.5})
        paddles(c, "clear")
        c.buttons |= {"PADDLE_L2": "X", "PADDLE_R1": "B"}
    elif name == "action":
        sticks(c, "default")
        set_values(c, {"deadzone": 0.05, "r_deadzone": 0.05})
        set_values(c, {"rumble": 1.5, "min_ms": 60})
        c.buttons |= {"PADDLE_L1": "RS", "PADDLE_L2": "X", "PADDLE_R1": "B", "PADDLE_R2": "A"}
    elif name == "platformer":
        set_values(c, {"deadzone": 0.08, "outer": 0.9, "r_deadzone": 0.08, "r_outer": 0.9})
        c.buttons |= {"PADDLE_L2": "X", "PADDLE_R1": "A"}
    elif name == "kbm":
        c.kbm = True
        c.buttons |= KBM_KEYS
    else:
        raise KeyError(name)
    return c
