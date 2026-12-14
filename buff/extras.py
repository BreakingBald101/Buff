"""The time-based extras: turbo, macros, and desktop mode's mouse.

These need the driver to keep updating while nothing new arrives from the controller (a
held turbo button keeps flickering, a macro steps on, a held stick keeps the pointer
moving), so each has a way to say it is still busy.
"""

from __future__ import annotations

import math

from buff import ecodes as E
from buff import tuning
from buff.linuxinput import UInput


def turbo_on(now: float, rate: float) -> bool:
    """Whether a turbo button is down at this moment: on and off, `rate` times a second."""
    return int(now * rate * 2) % 2 == 0


class MacroPlayer:
    """Plays one macro's steps: each step's buttons held for its time, then the next."""

    def __init__(self) -> None:
        self.steps: list[tuple[frozenset[str], int]] = []
        self.started = 0.0

    def start(self, steps: list[tuple[frozenset[str], int]], now: float) -> None:
        self.steps, self.started = steps, now

    @property
    def busy(self) -> bool:
        return bool(self.steps)

    def current(self, now: float) -> frozenset[str]:
        """The buttons the macro holds now (empty, and finished, once it's done)."""
        elapsed = (now - self.started) * 1000
        for names, ms in self.steps:
            if elapsed < ms:
                return names
            elapsed -= ms
        self.steps = []
        return frozenset()


MOUSE_NAME = "Buff mouse"
MOUSE_KEYS = {"A": E.BTN_LEFT, "B": E.BTN_RIGHT, "X": E.BTN_MIDDLE}
DESKTOP_KEYS = {"DUP": E.KEY_UP, "DDOWN": E.KEY_DOWN, "DLEFT": E.KEY_LEFT,
                "DRIGHT": E.KEY_RIGHT, "MENU": E.KEY_ENTER, "VIEW": E.KEY_ESC}
PIXELS_PER_SECOND = 1400  # pointer speed at full tilt, before the speed setting
SCROLLS_PER_SECOND = 14
STICK_DEADZONE = 0.12


class VirtualMouse:
    """A small virtual mouse for desktop mode."""

    def __init__(self, ui: UInput | None = None):
        self.ui = ui or UInput({E.EV_KEY: list(MOUSE_KEYS.values()),
                                E.EV_REL: [E.REL_X, E.REL_Y, E.REL_WHEEL, E.REL_HWHEEL]},
                               name=MOUSE_NAME, vendor=0x1209, product=0xB0FE, version=1,
                               bustype=E.BUS_VIRTUAL)
        self.down: set[int] = set()
        self.carry = [0.0, 0.0, 0.0, 0.0]  # fractions of a pixel / scroll step not yet sent
        self.last = None

    @classmethod
    def adopt(cls, fd: int) -> VirtualMouse:
        from buff.pad import adopt_uinput
        return cls(adopt_uinput(fd, MOUSE_NAME))

    @property
    def fd(self) -> int:
        return self.ui.fd

    def release(self) -> None:
        for code in self.down:
            self.ui.write(E.EV_KEY, code, 0)
        if self.down:
            self.ui.syn()
        self.down = set()
        self.last = None

    def close(self) -> None:
        self.release()
        self.ui.close()


def _shape(v: float) -> float:
    """Stick share (-1..1) to a speed share: a dead zone, then a curve for fine control."""
    mag = abs(v)
    if mag < STICK_DEADZONE:
        return 0.0
    share = (mag - STICK_DEADZONE) / (1 - STICK_DEADZONE)
    return math.copysign(share * share, v)


class Desktop:
    """Desktop mode: the controller as a mouse and a few keys."""

    def __init__(self, mouse: VirtualMouse):
        self.mouse = mouse

    def busy(self, lx: int, ly: int, ry: int) -> bool:
        return any(abs(v) / 32768 >= STICK_DEADZONE for v in (lx, ly, ry))

    def show(self, lx: int, ly: int, ry: int, rt: float, pressed: set[str], speed: float,
             now: float) -> set[int]:
        """Move, scroll and click; returns the keyboard keys to hold."""
        m = self.mouse
        dt = 0.0 if m.last is None else min(0.1, now - m.last)
        m.last = now
        moves = (_shape(lx / 32768) * PIXELS_PER_SECOND * speed * dt,
                 _shape(ly / 32768) * PIXELS_PER_SECOND * speed * dt,
                 -_shape(ry / 32768) * SCROLLS_PER_SECOND * dt)
        changed = False
        for i, (code, amount) in enumerate(zip((E.REL_X, E.REL_Y, E.REL_WHEEL), moves)):
            m.carry[i] += amount
            whole = int(m.carry[i])
            if whole:
                m.carry[i] -= whole
                m.ui.write(E.EV_REL, code, whole)
                changed = True
        if not any(moves):
            m.carry = [0.0, 0.0, 0.0, 0.0]
        want = {code for name, code in MOUSE_KEYS.items() if name in pressed}
        if rt > 0.5:
            want.add(E.BTN_LEFT)
        for code in want ^ m.down:
            m.ui.write(E.EV_KEY, code, int(code in want))
            changed = True
        m.down = want
        if changed:
            m.ui.syn()
        return {code for name, code in DESKTOP_KEYS.items() if name in pressed}


LOOK_PIXELS_PER_SECOND = 1600  # keyboard mode's view turning at full tilt, before look_speed
WASD_AT = 0.45                 # how far a stick goes before W, A, S or D is pressed


def gyro_mouse(m: VirtualMouse, dx: float, dy: float) -> None:
    """Gyro aiming by mouse: move by these many steps (fractions carried over)."""
    carry = getattr(m, "gyro_carry", [0.0, 0.0])
    moved = False
    for i, (code, amount) in enumerate(((E.REL_X, dx), (E.REL_Y, dy))):
        carry[i] += amount
        whole = int(carry[i])
        if whole:
            carry[i] -= whole
            m.ui.write(E.EV_REL, code, whole)
            moved = True
    m.gyro_carry = carry
    if moved:
        m.ui.syn()


def keyboard_mode(m: VirtualMouse, lx: int, ly: int, rx: int, ry: int, lt: float, rt: float,
                  speed: float, now: float) -> set[int]:
    """Keyboard-and-mouse mode: the right stick looks around with the mouse, RT and LT
    click; returns the W A S D keys the left stick holds."""
    dt = 0.0 if m.last is None else min(0.1, now - m.last)
    m.last = now
    moves = (_shape(rx / 32768) * LOOK_PIXELS_PER_SECOND * speed * dt,
             _shape(ry / 32768) * LOOK_PIXELS_PER_SECOND * speed * dt)
    changed = False
    for i, (code, amount) in enumerate(zip((E.REL_X, E.REL_Y), moves)):
        m.carry[i] += amount
        whole = int(m.carry[i])
        if whole:
            m.carry[i] -= whole
            m.ui.write(E.EV_REL, code, whole)
            changed = True
    if not any(moves):
        m.carry = [0.0, 0.0, 0.0, 0.0]
    want = set()
    if rt > 0.5:
        want.add(E.BTN_LEFT)
    if lt > 0.5:
        want.add(E.BTN_RIGHT)
    for code in want ^ m.down:
        m.ui.write(E.EV_KEY, code, int(code in want))
        changed = True
    m.down = want
    if changed:
        m.ui.syn()
    keys = set()
    x, y = lx / 32768, ly / 32768
    if y < -WASD_AT:
        keys.add(E.KEY_W)
    elif y > WASD_AT:
        keys.add(E.KEY_S)
    if x < -WASD_AT:
        keys.add(E.KEY_A)
    elif x > WASD_AT:
        keys.add(E.KEY_D)
    return keys


def macro_steps(c: tuning.Config, target: str) -> list[tuple[frozenset[str], int]]:
    return tuning.parse_macro(c.macros.get(target.split(":", 1)[1], "")) or []
