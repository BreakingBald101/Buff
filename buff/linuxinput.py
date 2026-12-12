"""Talking to Linux's input system directly: virtual devices (uinput) and reading or hiding
real ones (evdev). Plain Python, so Buff needs nothing compiled, which is what makes it
installable on SteamOS and other locked-down systems.

The struct layouts and ioctl numbers below are the kernel's stable interface
(linux/uinput.h and linux/input.h) for 64-bit x86 and ARM.
"""

from __future__ import annotations

import fcntl
import glob
import os
import struct
from collections import namedtuple
from types import SimpleNamespace

from buff import ecodes as E

EV_UINPUT, UI_FF_UPLOAD, UI_FF_ERASE = 0x0101, 1, 2

AbsInfo = namedtuple("AbsInfo", "value min max fuzz flat resolution")
DeviceInfo = namedtuple("DeviceInfo", "bustype vendor product version")
Event = namedtuple("Event", "type code value")

_IOC_WRITE, _IOC_READ = 1, 2


def _ioc(direction: int, kind: str, nr: int, size: int) -> int:
    return (direction << 30) | (size << 16) | (ord(kind) << 8) | nr


EVENT = struct.Struct("llHHi")       # struct input_event: time, type, code, value
SETUP = struct.Struct("HHHH80sI")    # struct uinput_setup: id, name, ff_effects_max
ABS_SETUP = struct.Struct("Hxxiiiiii")  # struct uinput_abs_setup: code, input_absinfo
ABSINFO = struct.Struct("iiiiii")
FF_EFFECT_SIZE = 48                  # struct ff_effect
UPLOAD = struct.Struct("Ii48s48s")   # struct uinput_ff_upload: request_id, retval, effect, old
ERASE = struct.Struct("IiI")         # struct uinput_ff_erase: request_id, retval, effect_id

UI_DEV_CREATE = _ioc(0, "U", 1, 0)
UI_DEV_DESTROY = _ioc(0, "U", 2, 0)
UI_DEV_SETUP = _ioc(_IOC_WRITE, "U", 3, SETUP.size)
UI_ABS_SETUP = _ioc(_IOC_WRITE, "U", 4, ABS_SETUP.size)
UI_SET_BIT = {E.EV_SYN: None, E.EV_KEY: 101, E.EV_REL: 102, E.EV_ABS: 103, E.EV_FF: 107}
UI_SET_EVBIT = _ioc(_IOC_WRITE, "U", 100, 4)
UI_BEGIN_FF_UPLOAD = _ioc(_IOC_READ | _IOC_WRITE, "U", 200, UPLOAD.size)
UI_END_FF_UPLOAD = _ioc(_IOC_WRITE, "U", 201, UPLOAD.size)
UI_BEGIN_FF_ERASE = _ioc(_IOC_READ | _IOC_WRITE, "U", 202, ERASE.size)
UI_END_FF_ERASE = _ioc(_IOC_WRITE, "U", 203, ERASE.size)

EVIOCGID = _ioc(_IOC_READ, "E", 0x02, 8)
EVIOCGRAB = _ioc(_IOC_WRITE, "E", 0x90, 4)


def EVIOCGNAME(size: int) -> int:
    return _ioc(_IOC_READ, "E", 0x06, size)


def EVIOCGBIT(ev: int, size: int) -> int:
    return _ioc(_IOC_READ, "E", 0x20 + ev, size)


def EVIOCGABS(axis: int) -> int:
    return _ioc(_IOC_READ, "E", 0x40 + axis, ABSINFO.size)


def _set_bit(fd: int, ev: int, code: int) -> None:
    fcntl.ioctl(fd, _ioc(_IOC_WRITE, "U", UI_SET_BIT[ev], 4), code)


def _read_events(fd: int):
    """Every event waiting on fd (none if nothing is)."""
    while True:
        try:
            data = os.read(fd, EVENT.size * 64)
        except BlockingIOError:
            return
        if not data:
            return
        for i in range(0, len(data) - EVENT.size + 1, EVENT.size):
            _s, _us, etype, code, value = EVENT.unpack_from(data, i)
            yield Event(etype, code, value)


class Upload:
    """One game's request to upload a force-feedback effect (answer it with end_upload)."""

    def __init__(self, raw: bytes):
        self.request_id, self.retval, effect, self._old = UPLOAD.unpack(raw)
        etype, eid, _direction, _button, _interval, length, _delay = struct.unpack_from(
            "HhHHHHH", effect)
        strong, weak = struct.unpack_from("HH", effect, 16)  # the union starts at 16
        self._effect = effect
        self.effect = SimpleNamespace(
            type=etype, id=eid, ff_replay=SimpleNamespace(length=length, delay=_delay),
            u=SimpleNamespace(ff_rumble_effect=SimpleNamespace(strong_magnitude=strong,
                                                               weak_magnitude=weak)))

    def pack(self) -> bytes:
        return UPLOAD.pack(self.request_id, self.retval, self._effect, self._old)


class Erase:
    def __init__(self, raw: bytes):
        self.request_id, self.retval, self.effect_id = ERASE.unpack(raw)

    def pack(self) -> bytes:
        return ERASE.pack(self.request_id, self.retval, self.effect_id)


class UInput:
    """A virtual input device. `events` maps an event type to its codes; for EV_ABS each
    entry is (code, AbsInfo)."""

    def __init__(self, events: dict, name: str, vendor: int = 0, product: int = 0,
                 version: int = 1, bustype: int = E.BUS_VIRTUAL, max_effects: int = 0,
                 path: str = "/dev/uinput"):
        self.name = name
        self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            for ev, codes in events.items():
                fcntl.ioctl(self.fd, UI_SET_EVBIT, ev)
                for entry in codes:
                    code = entry[0] if isinstance(entry, tuple) else entry
                    _set_bit(self.fd, ev, code)
                    if ev == E.EV_ABS:
                        a = entry[1]
                        fcntl.ioctl(self.fd, UI_ABS_SETUP, ABS_SETUP.pack(
                            code, a.value, a.min, a.max, a.fuzz, a.flat, a.resolution))
            fcntl.ioctl(self.fd, UI_DEV_SETUP, SETUP.pack(
                bustype, vendor, product, version, name.encode()[:79], max_effects))
            fcntl.ioctl(self.fd, UI_DEV_CREATE)
        except OSError:
            os.close(self.fd)
            raise

    @classmethod
    def adopt(cls, fd: int, name: str) -> UInput:
        """Wrap a virtual device created earlier (its /dev/uinput file, kept open)."""
        ui = cls.__new__(cls)
        ui.fd, ui.name = fd, name
        os.set_blocking(fd, False)
        return ui

    def write(self, etype: int, code: int, value: int) -> None:
        os.write(self.fd, EVENT.pack(0, 0, etype, code, value))

    def syn(self) -> None:
        self.write(E.EV_SYN, E.SYN_REPORT, 0)

    def read(self):
        return _read_events(self.fd)

    def begin_upload(self, request_id: int) -> Upload:
        buf = bytearray(UPLOAD.pack(request_id, 0, bytes(48), bytes(48)))
        fcntl.ioctl(self.fd, UI_BEGIN_FF_UPLOAD, buf)
        return Upload(bytes(buf))

    def end_upload(self, upload: Upload) -> None:
        fcntl.ioctl(self.fd, UI_END_FF_UPLOAD, upload.pack())

    def begin_erase(self, request_id: int) -> Erase:
        buf = bytearray(ERASE.pack(request_id, 0, 0))
        fcntl.ioctl(self.fd, UI_BEGIN_FF_ERASE, buf)
        return Erase(bytes(buf))

    def end_erase(self, erase: Erase) -> None:
        fcntl.ioctl(self.fd, UI_END_FF_ERASE, erase.pack())

    def close(self) -> None:
        try:
            fcntl.ioctl(self.fd, UI_DEV_DESTROY)
        except OSError:
            pass
        os.close(self.fd)


def list_devices() -> list[str]:
    return sorted(glob.glob("/dev/input/event*"), key=lambda p: int(p.rsplit("event", 1)[1]))


class InputDevice:
    """A real input device (/dev/input/eventN): its identity, what it can send, and
    hiding it from everything else (grab)."""

    def __init__(self, path: str):
        self.path = path
        self.fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            buf = bytearray(8)
            fcntl.ioctl(self.fd, EVIOCGID, buf)
            self.info = DeviceInfo(*struct.unpack("HHHH", buf))
            name = bytearray(256)
            fcntl.ioctl(self.fd, EVIOCGNAME(256), name)
            self.name = bytes(name).split(b"\0", 1)[0].decode(errors="replace")
        except OSError:
            os.close(self.fd)
            raise

    def _bits(self, ev: int, count: int) -> list[int]:
        buf = bytearray((count + 7) // 8)
        fcntl.ioctl(self.fd, EVIOCGBIT(ev, len(buf)), buf)
        return [i for i in range(count) if buf[i // 8] >> (i % 8) & 1]

    def capabilities(self) -> dict:
        caps: dict = {}
        for ev in self._bits(0, 0x20):
            if ev == E.EV_SYN:
                continue
            codes = self._bits(ev, 0x300)
            if ev == E.EV_ABS:
                out = []
                for code in codes:
                    buf = bytearray(ABSINFO.size)
                    fcntl.ioctl(self.fd, EVIOCGABS(code), buf)
                    out.append((code, AbsInfo(*ABSINFO.unpack(buf))))
                codes = out
            caps[ev] = codes
        return caps

    def read(self):
        return _read_events(self.fd)

    def grab(self) -> None:
        fcntl.ioctl(self.fd, EVIOCGRAB, 1)

    def ungrab(self) -> None:
        fcntl.ioctl(self.fd, EVIOCGRAB, 0)

    def close(self) -> None:
        try:
            os.close(self.fd)
        except OSError:
            pass
