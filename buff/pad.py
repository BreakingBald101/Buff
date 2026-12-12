"""The virtual Xbox 360 pad games see, laid out exactly like Linux's own Xbox driver."""

from __future__ import annotations

from evdev import AbsInfo, UInput
from evdev import ecodes as E

NAME = "Microsoft X-Box 360 pad (Buff)"
VENDOR, PRODUCT, VERSION = 0x045E, 0x028E, 0x0110  # what games and SDL know as an Xbox 360 pad

KEYS = {
    "A": E.BTN_A, "B": E.BTN_B, "X": E.BTN_X, "Y": E.BTN_Y,
    "LB": E.BTN_TL, "RB": E.BTN_TR, "VIEW": E.BTN_SELECT, "MENU": E.BTN_START,
    "HOME": E.BTN_MODE, "LS": E.BTN_THUMBL, "RS": E.BTN_THUMBR,
}
STICK = AbsInfo(value=0, min=-32768, max=32767, fuzz=16, flat=128, resolution=0)
TRIG = AbsInfo(value=0, min=0, max=255, fuzz=0, flat=0, resolution=0)
HATI = AbsInfo(value=0, min=-1, max=1, fuzz=0, flat=0, resolution=0)


class VirtualPad:
    def __init__(self, ui: UInput | None = None):
        self.ui = ui or UInput(
            {
                E.EV_KEY: list(KEYS.values()),
                E.EV_ABS: [(E.ABS_X, STICK), (E.ABS_Y, STICK), (E.ABS_RX, STICK),
                           (E.ABS_RY, STICK), (E.ABS_Z, TRIG), (E.ABS_RZ, TRIG),
                           (E.ABS_HAT0X, HATI), (E.ABS_HAT0Y, HATI)],
            },
            name=NAME, vendor=VENDOR, product=PRODUCT, version=VERSION, bustype=E.BUS_USB,
        )
        self.sent: dict[tuple[int, int], int] = {}

    def _set(self, etype: int, code: int, value: int) -> bool:
        if self.sent.get((etype, code)) == value:
            return False
        self.sent[(etype, code)] = value
        self.ui.write(etype, code, value)
        return True

    def show(self, lx: int, ly: int, rx: int, ry: int, lt: float, rt: float,
             buttons: set[str]) -> None:
        """Send one frame; only what changed goes out."""
        if "LT" in buttons:
            lt = 1.0
        if "RT" in buttons:
            rt = 1.0
        changed = False
        for code, v in ((E.ABS_X, lx), (E.ABS_Y, ly), (E.ABS_RX, rx), (E.ABS_RY, ry),
                        (E.ABS_Z, round(lt * 255)), (E.ABS_RZ, round(rt * 255)),
                        (E.ABS_HAT0X, ("DRIGHT" in buttons) - ("DLEFT" in buttons)),
                        (E.ABS_HAT0Y, ("DDOWN" in buttons) - ("DUP" in buttons))):
            changed |= self._set(E.EV_ABS, code, v)
        for name, code in KEYS.items():
            changed |= self._set(E.EV_KEY, code, int(name in buttons))
        if changed:
            self.ui.syn()

    def neutral(self) -> None:
        self.show(0, 0, 0, 0, 0.0, 0.0, set())

    def close(self) -> None:
        self.neutral()
        self.ui.close()
