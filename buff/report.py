"""Decoding the receiver's raw gamepad message (report 0x06, 16 bytes).

Layout, from the receiver's own HID description (bit offsets after the report id):
  0-63     left stick X, Y, right stick X, Y: signed 16-bit, little-endian
  64-73    left trigger, 0-1023
  74-83    right trigger, 0-1023
  84-87    d-pad as a hat: 0 = up, then clockwise to 7; 8 or more = centred
  88-106   buttons 1-19, one bit each
  107-119  a vendor field the description doesn't explain, which Linux ignores:
           it carries the back paddles and the side (SAX) buttons
"""

from __future__ import annotations

from dataclasses import dataclass, field

REPORT_ID = 0x06
REPORT_LEN = 16

# Button numbers (1-based) to names, worked out with the setup app's mapping run.
BUTTONS = {
    1: "A", 2: "B", 3: "X", 4: "Y", 5: "LB", 6: "RB", 7: "VIEW", 8: "MENU",
    9: "LS", 10: "RS", 11: "HOME", 12: "G1", 13: "G2", 14: "G3", 15: "G4", 16: "G5",
    17: "PROFILE", 18: "B18", 19: "B19",
}
# Bits of the vendor field. Which paddle is which within a side is still to confirm.
EXTRAS = {
    0: "PADDLE_L1", 1: "PADDLE_L2", 2: "PADDLE_R1", 3: "PADDLE_R2",  # P1, P2, P3, P4
    4: "SAX_L", 5: "SAX_R",
}
# Hat value to d-pad directions pressed.
HAT = {
    0: {"DUP"}, 1: {"DUP", "DRIGHT"}, 2: {"DRIGHT"}, 3: {"DDOWN", "DRIGHT"},
    4: {"DDOWN"}, 5: {"DDOWN", "DLEFT"}, 6: {"DLEFT"}, 7: {"DUP", "DLEFT"},
}


@dataclass
class State:
    lx: int = 0
    ly: int = 0
    rx: int = 0
    ry: int = 0
    lt: int = 0  # 0-1023
    rt: int = 0
    pressed: set[str] = field(default_factory=set)  # buttons, d-pad directions and extras

    def copy(self) -> State:
        return State(self.lx, self.ly, self.rx, self.ry, self.lt, self.rt, set(self.pressed))


def _bits(data: bytes, start: int, count: int) -> int:
    """Read `count` bits starting at bit `start` (after the report id), little-endian."""
    value = int.from_bytes(data[1:], "little")
    return (value >> start) & ((1 << count) - 1)


def _s16(v: int) -> int:
    return v - 0x10000 if v & 0x8000 else v


def parse(data: bytes) -> State | None:
    """The state in one raw message, or None if it isn't a gamepad message."""
    if len(data) < REPORT_LEN or data[0] != REPORT_ID:
        return None
    st = State(
        lx=_s16(_bits(data, 0, 16)),
        ly=_s16(_bits(data, 16, 16)),
        rx=_s16(_bits(data, 32, 16)),
        ry=_s16(_bits(data, 48, 16)),
        lt=_bits(data, 64, 10),
        rt=_bits(data, 74, 10),
    )
    st.pressed |= HAT.get(_bits(data, 84, 4), set())
    buttons = _bits(data, 88, 19)
    st.pressed |= {name for n, name in BUTTONS.items() if buttons >> (n - 1) & 1}
    vendor = _bits(data, 107, 13)
    st.pressed |= {name for bit, name in EXTRAS.items() if vendor >> bit & 1}
    return st


class Decopier:
    """Hides the copies the controller's own profile adds to the extra buttons.

    The side buttons and paddles also press a normal button or d-pad direction
    (set by the controller's stored profile). Whatever standard input turns on in
    the same message as an extra button is treated as its copy until that extra is
    let go, so the extra can do its own job instead.
    """

    def __init__(self) -> None:
        self.copies: dict[str, set[str]] = {}
        self.prev: set[str] = set()

    def apply(self, st: State) -> State:
        now = set(st.pressed)
        new = now - self.prev
        new_extras = {n for n in new if n in EXTRAS.values()}
        for extra in new_extras:
            self.copies[extra] = {n for n in new if n not in EXTRAS.values()}
        for extra in list(self.copies):
            if extra not in now:
                del self.copies[extra]
        self.prev = now
        hidden = set().union(*self.copies.values()) if self.copies else set()
        out = st.copy()
        out.pressed = now - hidden
        return out
