"""Reading a HID report descriptor: where each control sits in the device's messages.

Every HID device describes its own messages. Reading that description, rather than
assuming fixed positions, lets Buff follow a firmware update that moves things around,
and is the starting point for other models.
"""

from __future__ import annotations

from dataclasses import dataclass

GENERIC_DESKTOP, BUTTON_PAGE = 0x01, 0x09
X, Y, Z, RX, RY, RZ, HAT = 0x30, 0x31, 0x32, 0x33, 0x34, 0x35, 0x39
GAMEPAD, JOYSTICK = 0x05, 0x04


@dataclass(frozen=True)
class Field:
    page: int
    usage: int
    offset: int  # in bits, after the report id byte
    size: int    # in bits
    signed: bool
    lmin: int = 0
    lmax: int = 0

    def read(self, body: int) -> int:
        """This field's value, given the message after the report id as one integer."""
        raw = (body >> self.offset) & ((1 << self.size) - 1)
        if self.signed and raw >> (self.size - 1) & 1:
            raw -= 1 << self.size
        return raw


@dataclass
class Report:
    report_id: int
    application: int  # e.g. GAMEPAD
    fields: list[Field]
    bits: int = 0  # total size after the report id

    def find(self, page: int, usage: int) -> Field | None:
        return next((f for f in self.fields if f.page == page and f.usage == usage), None)

    def buttons(self) -> dict[int, Field]:
        """Button number (1, 2, ...) -> its one-bit field."""
        return {f.usage: f for f in self.fields if f.page == BUTTON_PAGE}


def _value(data: bytes, signed: bool) -> int:
    v = int.from_bytes(data, "little") if data else 0
    if signed and data and v >> (len(data) * 8 - 1):
        v -= 1 << (len(data) * 8)
    return v


MAX_COUNT = 4096  # more controls than this in one report: a damaged description


def parse(desc: bytes) -> dict[int, Report]:
    """Input reports by report id (0 when the device doesn't use ids)."""
    globals_ = {"page": 0, "lmin": 0, "lmax": 0, "size": 0, "count": 0, "id": 0}
    stack: list[dict] = []
    usages: list[tuple[int, int]] = []
    umin: tuple[int, int] | None = None
    apps: list[int] = []
    reports: dict[int, Report] = {}
    broken: set[int] = set()
    i = 0
    while i < len(desc):
        prefix = desc[i]
        if prefix == 0xFE:  # long item: skip it
            i += 3 + (desc[i + 1] if i + 1 < len(desc) else 0)
            continue
        size = (0, 1, 2, 4)[prefix & 3]
        data = desc[i + 1:i + 1 + size]
        tag, kind = prefix >> 4, (prefix >> 2) & 3
        i += 1 + size
        if kind == 1:  # global
            if tag == 0:
                globals_["page"] = _value(data, False)
            elif tag == 1:
                globals_["lmin"] = _value(data, True)
            elif tag == 2:
                globals_["lmax"] = _value(data, globals_["lmin"] < 0)
            elif tag == 7:
                globals_["size"] = _value(data, False)
            elif tag == 8:
                globals_["id"] = _value(data, False)
            elif tag == 9:
                globals_["count"] = _value(data, False)
            elif tag == 10:
                stack.append(dict(globals_))
            elif tag == 11 and stack:
                globals_ = stack.pop()
        elif kind == 2:  # local
            full = len(data) == 4
            v = _value(data, False)
            page, usage = ((v >> 16, v & 0xFFFF) if full else (globals_["page"], v))
            if tag == 0:
                usages.append((page, usage))
            elif tag == 1:
                umin = (page, usage)
            elif tag == 2 and umin:
                usages.extend((umin[0], u) for u in range(umin[1], usage + 1))
                umin = None
        elif kind == 0:  # main
            if tag == 10:  # collection
                if data and data[0] == 1 and usages:  # application
                    apps.append(usages[0][1])
                usages = []
            elif tag == 12:  # end collection
                usages = []
            elif tag == 8:  # input
                flags = _value(data, False)
                rid = globals_["id"]
                n, bits = globals_["count"], globals_["size"]
                if not 0 <= rid <= 255 or not 0 <= bits <= 32 or not 0 <= n <= MAX_COUNT:
                    broken.add(rid)  # impossible for a real controller: a damaged description
                    usages = []
                    continue
                rep = reports.setdefault(rid, Report(rid, apps[-1] if apps else 0, []))
                constant, variable = flags & 1, flags >> 1 & 1
                if not constant and variable and bits:  # (a 0-bit control holds nothing)
                    for k in range(n):
                        if not usages:
                            break
                        page, usage = usages[min(k, len(usages) - 1)]
                        rep.fields.append(Field(page, usage, rep.bits + k * bits, bits,
                                                globals_["lmin"] < 0, globals_["lmin"],
                                                globals_["lmax"]))
                rep.bits += n * bits
                usages = []
            elif tag in (9, 11):  # output, feature: not needed
                usages = []
    return {rid: rep for rid, rep in reports.items() if rid not in broken}


def gamepad_report(desc: bytes) -> Report | None:
    for rep in parse(desc).values():
        if rep.application in (GAMEPAD, JOYSTICK) and rep.find(GENERIC_DESKTOP, X):
            return rep
    return None
