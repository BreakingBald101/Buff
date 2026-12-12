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
PROP_MODE, PROP_ECO = 0x03, 0x0B
PROP_BATTERY, PROP_CHARGE = 0x0F, 0x10  # battery in tenths of a percent; charging state
HARDWARE, SOFTWARE = 1, 2
LINK = {"wired": 0x08, "wireless": 0x09}


class CommandError(Exception):
    pass


class Commands:
    def __init__(self, node: str, link: int):
        self.fd = os.open(node, os.O_RDWR | os.O_NONBLOCK)
        self.link = link

    def close(self) -> None:
        try:
            os.close(self.fd)
        except OSError:
            pass

    def request(self, body: list[int], timeout: float = 1.0) -> bytes:
        while select.select([self.fd], [], [], 0)[0]:  # drop stale replies
            try:
                os.read(self.fd, 128)
            except BlockingIOError:
                break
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
            if len(reply) >= 4 and reply[0] == 0x01 and reply[2] == body[0]:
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

    def battery(self) -> tuple[int, int]:
        """(percent, charging state) - see status.CHARGING / ON_BATTERY / FULL."""
        r = self.request([GET, PROP_BATTERY, 0x00])
        if r[3] != 0:
            raise CommandError(f"battery refused (status {r[3]:#04x})")
        level = round(int.from_bytes(r[4:6], "little") / 10)
        r = self.request([GET, PROP_CHARGE, 0x00])
        return max(0, min(100, level)), (r[4] if r[3] == 0 else 0)

    def eco_on(self) -> bool:
        return self.get(PROP_ECO) != 0

    def turn_eco_off(self) -> None:
        """Software mode for a moment, eco off, then hardware mode again whatever happens."""
        self.set(PROP_MODE, SOFTWARE)
        try:
            self.set(PROP_ECO, 0)
        finally:
            self.set(PROP_MODE, HARDWARE)
