"""The controller's command channel (Corsair's own protocol), for the few settings Buff needs.

Requests are 64-byte output reports with id 0x02 on the vendor interface:
    02 <link> <command> <data...>
link is 0x08 over the cable and 0x09 through the wireless receiver. Replies are input
reports with id 0x01:  01 <channel> <command echo> <status> <data...>; status 0 = ok,
0x09 = refused because the controller is in hardware mode.

Commands used:  01 = set property, 02 = get property, 12 = keep-alive.
Properties used: 03 = mode (1 hardware, 2 software), 0b = eco mode (1 on, 0 off),
0f = battery (tenths of a percent, 2 bytes), 10 = charging (1 charging, 2 on battery, 3 full).

Eco mode saves battery by switching the rumble motors off, and a hardware press of G5
toggles it. Setting it is refused in hardware mode, so Buff switches to software mode for
a moment, turns eco off, and switches straight back. The setting then sticks.
"""

from __future__ import annotations

import os
import select
import time

SET, GET, KEEPALIVE = 0x01, 0x02, 0x12
OPEN, WRITE = 0x0D, 0x06
LEDS = 9  # the controller's lights, written as 9 reds, then 9 greens, then 9 blues
# All the lights show one colour: the controller only uses the first slot of each.
PROP_MODE, PROP_ECO = 0x03, 0x0B
PROP_FIRMWARE = 0x13
PROP_SLEEP_ON, PROP_SLEEP_MS = 0x0D, 0x0E  # the controller's own sleep timer
PROP_BATTERY, PROP_CHARGE = 0x0F, 0x10  # battery in tenths of a percent; charging state
HARDWARE, SOFTWARE = 1, 2
REPLY_MIN = 8  # the furthest any command reads into a reply
LINK = {"wired": 0x08, "wireless": 0x09}


EVENT, KEYS = 0x03, 0x02  # unasked messages: in software mode, the extra buttons arrive here
# Bits of a software-mode key message (a 32-bit mask in bytes 3-6): the extra buttons, which
# the gamepad message leaves out in that mode. Same order as the gamepad message's vendor bits.
SOFT_KEYS = {18: "PADDLE_L1", 19: "PADDLE_L2", 20: "PADDLE_R1", 21: "PADDLE_R2",
             22: "SAX_L", 23: "SAX_R", 26: "G1", 27: "G2", 28: "G3", 29: "G4", 30: "G5"}


def key_mask(pkt: bytes) -> int | None:
    """The pressed-keys mask in a software-mode key message; None for other messages."""
    if len(pkt) >= 7 and pkt[0] == EVENT and pkt[2] == KEYS:
        return int.from_bytes(pkt[3:7], "little")
    return None


def soft_keys(mask: int) -> set[str]:
    return {name for bit, name in SOFT_KEYS.items() if mask >> bit & 1}


class CommandError(Exception):
    pass


class Commands:
    def __init__(self, node: str, link: int):
        self.fd = os.open(node, os.O_RDWR | os.O_NONBLOCK)
        self.link = link
        self.events: list[bytes] = []  # key messages that came while waiting for a reply

    def read_events(self) -> list[bytes]:
        """Key messages waiting (software mode's extra buttons), oldest first."""
        while True:
            try:
                pkt = os.read(self.fd, 128)
            except (BlockingIOError, InterruptedError):
                break
            if not pkt:
                break
            if pkt[0] == EVENT:
                self.events.append(pkt)
        out, self.events = self.events, []
        return out

    def close(self) -> None:
        try:
            os.close(self.fd)
        except OSError:
            pass

    def request(self, body: list[int], timeout: float = 1.0) -> bytes:
        while select.select([self.fd], [], [], 0)[0]:  # drop stale replies (keep key messages)
            try:
                stale = os.read(self.fd, 128)
            except BlockingIOError:
                break
            if stale and stale[0] == EVENT:
                self.events.append(stale)
        pkt = bytes([0x02, self.link, *body])
        os.write(self.fd, pkt + bytes(64 - len(pkt)))
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if not select.select([self.fd], [], [], 0.05)[0]:
                continue
            try:
                reply = os.read(self.fd, 128)
            except BlockingIOError:
                continue
            if reply and reply[0] == EVENT:
                self.events.append(reply)
                continue
            # (too short to hold an answer: passed over, so every caller can read up to
            # byte 8 without checking; real replies are 64 bytes)
            if len(reply) >= REPLY_MIN and reply[0] == 0x01 and reply[2] == body[0]:
                return reply
        raise CommandError(f"no reply to command {body[0]:#04x}")

    def get(self, prop: int) -> int:
        r = self.request([GET, prop, 0x00])
        if r[3] != 0:
            raise CommandError(f"get {prop:#04x} refused (status {r[3]:#04x})")
        return r[4]

    def set(self, prop: int, value: int) -> None:
        r = self.request([SET, prop, 0x00, value])
        if r[3] != 0:
            raise CommandError(f"set {prop:#04x} refused (status {r[3]:#04x})")

    def firmware(self) -> str:
        """The controller's firmware version, e.g. '0.28.133'."""
        r = self.request([GET, PROP_FIRMWARE, 0x00])
        if r[3] != 0:
            raise CommandError(f"firmware refused (status {r[3]:#04x})")
        return f"{r[4]}.{r[5]}.{r[6]}"

    def battery(self) -> tuple[int, int]:
        """(percent, charging state) - see status.CHARGING / ON_BATTERY / FULL."""
        r = self.request([GET, PROP_BATTERY, 0x00])
        if r[3] != 0:
            raise CommandError(f"battery refused (status {r[3]:#04x})")
        level = round(int.from_bytes(r[4:6], "little") / 10)
        r = self.request([GET, PROP_CHARGE, 0x00])
        return max(0, min(100, level)), (r[4] if r[3] == 0 else 0)

    def charge_state(self, timeout: float = 1.0) -> int | None:
        """Just the charging state (see status.CHARGING / ON_BATTERY / FULL); None if
        the controller didn't answer in time."""
        try:
            r = self.request([GET, PROP_CHARGE, 0x00], timeout)
        except CommandError:
            return None
        return r[4] if r[3] == 0 else None

    def mode(self) -> int:
        return self.get(PROP_MODE)

    def software_mode(self) -> None:
        self.set(PROP_MODE, SOFTWARE)

    def hardware_mode(self) -> None:
        self.set(PROP_MODE, HARDWARE)

    def open_lights(self) -> None:
        """Open the lighting endpoint (needed once per software-mode session)."""
        r = self.request([OPEN, 0x00, 0x01])
        if r[3] not in (0, 0x03):  # 0x03: already open
            raise CommandError(f"lights endpoint refused (status {r[3]:#04x})")

    def write_lights(self, colours: list[tuple[int, int, int]]) -> None:
        """Set each of the 9 lights; (0, 0, 0) is off. Software mode only."""
        colours = (list(colours) + [colours[-1]] * LEDS)[:LEDS]
        # 0 seems to mean "leave as is" to the controller, so the dimmest step stands for off.
        data = ([max(1, c[0]) for c in colours] + [max(1, c[1]) for c in colours]
                + [max(1, c[2]) for c in colours])
        r = self.request([WRITE, 0x00, len(data) & 0xFF, len(data) >> 8, 0x00, 0x00, *data])
        if r[3] != 0:
            raise CommandError(f"lights write refused (status {r[3]:#04x})")

    def eco_on(self) -> bool:
        return self.get(PROP_ECO) != 0

    def sleep_minutes(self) -> int | None:
        """The controller's sleep timer in minutes, or None if it never sleeps."""
        if self.get(PROP_SLEEP_ON) == 0:
            return None
        r = self.request([GET, PROP_SLEEP_MS, 0x00])
        if r[3] != 0:
            raise CommandError(f"get sleep timer refused (status {r[3]:#04x})")
        return round(int.from_bytes(r[4:8], "little") / 60000)

    def set_sleep(self, minutes: int | None, soft: bool = False) -> None:
        """Set the sleep timer (None = never sleep)."""
        self.set_sleep_ms(minutes is not None, (minutes or 0) * 60000, soft)

    def sleep_timer(self) -> tuple[bool, int]:
        """The sleep timer exactly as the controller has it: (on, milliseconds)."""
        on = self.get(PROP_SLEEP_ON) != 0
        r = self.request([GET, PROP_SLEEP_MS, 0x00])
        if r[3] != 0:
            raise CommandError(f"get sleep timer refused (status {r[3]:#04x})")
        return on, int.from_bytes(r[4:8], "little")

    def set_sleep_ms(self, on: bool, ms: int, soft: bool = False) -> None:
        """Set the sleep timer in milliseconds (a few seconds switches the controller off
        soon after it's put down). The controller only takes it in software mode, so
        unless it's there already, switch for a moment and back."""
        if not soft:
            self.set(PROP_MODE, SOFTWARE)
        try:
            self.set(PROP_SLEEP_ON, 1 if on else 0)
            if on:
                ms = max(1000, min(int(ms), 0xFFFFFFFF))
                r = self.request([SET, PROP_SLEEP_MS, 0x00, *ms.to_bytes(4, "little")])
                if r[3] != 0:
                    raise CommandError(f"set sleep timer refused (status {r[3]:#04x})")
        finally:
            if not soft:
                self.set(PROP_MODE, HARDWARE)

    def turn_eco_off(self) -> None:
        """Eco off. The controller only takes it in software mode: if it's there already
        (the driver showing Buff's light), just set it and leave the mode alone, or the
        driver would lose its light and extra buttons without knowing. Otherwise software
        mode for a moment, eco off, then hardware mode again whatever happens."""
        if self.mode() == SOFTWARE:
            self.set(PROP_ECO, 0)
            return
        self.set(PROP_MODE, SOFTWARE)
        try:
            self.set(PROP_ECO, 0)
        finally:
            self.set(PROP_MODE, HARDWARE)
