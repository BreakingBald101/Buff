"""The virtual Xbox 360 pad games see, laid out exactly like Linux's own Xbox driver."""

from __future__ import annotations

import ctypes
import os

from evdev import AbsInfo, UInput
from evdev import ecodes as E
from evdev import uinput as _uinput_mod

from buff.rumble import Effect, Mixer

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


def adopt_uinput(fd: int, name: str) -> UInput:
    """Wrap an already-created uinput device's open file as a python-evdev UInput."""
    ui = UInput.__new__(UInput)
    ui.fd = fd
    ui.device = None
    ui.name = name
    ui.dll = ctypes.CDLL(_uinput_mod._uinput.__file__)
    ui.dll._uinput_begin_upload.restype = ctypes.c_int
    ui.dll._uinput_end_upload.restype = ctypes.c_int
    os.set_blocking(fd, False)
    return ui


class VirtualPad:
    def __init__(self, ui: UInput | None = None):
        self.ui = ui or UInput(
            {
                E.EV_KEY: list(KEYS.values()),
                E.EV_ABS: [(E.ABS_X, STICK), (E.ABS_Y, STICK), (E.ABS_RX, STICK),
                           (E.ABS_RY, STICK), (E.ABS_Z, TRIG), (E.ABS_RZ, TRIG),
                           (E.ABS_HAT0X, HATI), (E.ABS_HAT0Y, HATI)],
                E.EV_FF: [E.FF_RUMBLE],
            },
            name=NAME, vendor=VENDOR, product=PRODUCT, version=VERSION, bustype=E.BUS_USB,
            max_effects=16,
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

    @classmethod
    def adopt(cls, fd: int) -> VirtualPad:
        """Take over a pad created by an earlier run of the driver (its /dev/uinput file,
        handed back by systemd), so games keep the same controller across restarts."""
        return cls(adopt_uinput(fd, NAME))

    @property
    def fd(self) -> int:
        return self.ui.fd

    def service_ff(self, mixer: Mixer) -> None:
        """Answer the games' rumble requests. Must run promptly even with no controller:
        a game uploading an effect waits until it's answered."""
        for ev in self.ui.read():
            if ev.type == E.EV_UINPUT and ev.code == E.UI_FF_UPLOAD:
                upload = self.ui.begin_upload(ev.value)
                upload.retval = -22  # EINVAL unless it's a rumble we take
                try:
                    eff = upload.effect
                    if eff.type == E.FF_RUMBLE:
                        r = eff.u.ff_rumble_effect
                        mixer.upload(eff.id, Effect(r.strong_magnitude, r.weak_magnitude,
                                                    eff.ff_replay.length))
                        upload.retval = 0
                finally:
                    self.ui.end_upload(upload)  # the game waits until this is answered
            elif ev.type == E.EV_UINPUT and ev.code == E.UI_FF_ERASE:
                erase = self.ui.begin_erase(ev.value)
                try:
                    mixer.erase(erase.effect_id)
                    erase.retval = 0
                finally:
                    self.ui.end_erase(erase)
            elif ev.type == E.EV_FF and ev.code != E.FF_GAIN:
                mixer.play(ev.code, ev.value)

    def neutral(self) -> None:
        self.show(0, 0, 0, 0, 0.0, 0.0, set())

    def close(self) -> None:
        self.neutral()
        self.ui.close()


KEYBOARD_NAME = "Buff keyboard"
KEY_RANGE = range(E.KEY_ESC, E.KEY_MICMUTE + 1)


class VirtualKeyboard:
    """A virtual keyboard for extra buttons set to keyboard keys."""

    def __init__(self, ui: UInput | None = None):
        self.ui = ui or UInput({E.EV_KEY: list(KEY_RANGE)}, name=KEYBOARD_NAME,
                               vendor=0x1209, product=0xB0FF, version=1, bustype=E.BUS_VIRTUAL)
        self.down: set[int] = set()

    @classmethod
    def adopt(cls, fd: int) -> VirtualKeyboard:
        return cls(adopt_uinput(fd, KEYBOARD_NAME))

    @property
    def fd(self) -> int:
        return self.ui.fd

    def show(self, codes: set[int]) -> None:
        """Hold exactly these keys down."""
        if codes == self.down:
            return
        for code in sorted(self.down - codes):
            self.ui.write(E.EV_KEY, code, 0)
        for code in sorted(codes - self.down):
            self.ui.write(E.EV_KEY, code, 1)
        self.ui.syn()
        self.down = set(codes)

    def release_all(self) -> None:
        self.show(set())

    def close(self) -> None:
        self.release_all()
        self.ui.close()
