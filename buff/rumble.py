"""Rumble: games' force-feedback effects in, the controller's motor command out.

The command is the receiver's/controller's output report 0x09, an Xbox-style rumble
message (the same one SCUF's own software and OpenLinkHub send):

  09 00 6a 09 00 03 00 00 <heavy> <light> 10 00 eb

heavy is the big low-frequency motor, light the small high-frequency one, each 0-255.
The 10 near the end is a short built-in duration, so while rumble should continue Buff
repeats the command every 100 ms; it always ends with an explicit stop.

Nothing buzzes while the controller's eco mode is on: see control.py.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass

REPORT_ID = 0x09


def packet(heavy: int, light: int) -> bytes:
    h, li = (max(0, min(255, int(v))) for v in (heavy, light))
    return bytes([REPORT_ID, 0x00, 0x6A, 0x09, 0x00, 0x03, 0x00, 0x00, h, li, 0x10, 0x00, 0xEB])


@dataclass
class Effect:
    strong: int  # 0-65535, as games give it
    weak: int
    length_ms: int  # 0 = until stopped


class Mixer:
    """Keeps the games' uploaded effects and works out what the motors should do now.

    Playing effects are combined by taking the strongest of each motor. An effect with
    a length stops by itself; one without plays until the game stops it.
    """

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.effects: dict[int, Effect] = {}
        self.playing: dict[int, float | None] = {}  # effect id -> end time (None = no end)
        self.gain = 1.0
        self.heavy_gain = 1.0  # each motor on top of gain
        self.light_gain = 1.0
        self.min_ms = 0  # stretch effects shorter than this
        self.last_length = 0  # length of the most recently started effect, for the log

    def upload(self, effect_id: int, effect: Effect) -> None:
        self.effects[effect_id] = effect

    def erase(self, effect_id: int) -> None:
        self.effects.pop(effect_id, None)
        self.playing.pop(effect_id, None)

    def play(self, effect_id: int, count: int) -> None:
        effect = self.effects.get(effect_id)
        if effect is None or count <= 0:
            self.playing.pop(effect_id, None)
            return
        self.last_length = effect.length_ms
        length = max(effect.length_ms, self.min_ms) if effect.length_ms else 0
        end = None if length == 0 else self.clock() + length * count / 1000
        self.playing[effect_id] = end

    def dump(self) -> dict:
        return {str(i): [e.strong, e.weak, e.length_ms] for i, e in self.effects.items()}

    def restore(self, data: dict) -> None:
        for i, (strong, weak, length) in data.items():
            self.effects[int(i)] = Effect(int(strong), int(weak), int(length))

    def stop_all(self) -> None:
        self.playing.clear()

    def level(self) -> tuple[int, int]:
        """(heavy, light) motor levels 0-255 right now; finished effects drop out."""
        now = self.clock()
        for eid, end in list(self.playing.items()):
            if end is not None and now >= end:
                del self.playing[eid]
        heavy = max((self.effects[e].strong for e in self.playing if e in self.effects), default=0)
        light = max((self.effects[e].weak for e in self.playing if e in self.effects), default=0)
        return (min(255, round(heavy / 65535 * 255 * self.gain * self.heavy_gain)),
                min(255, round(light / 65535 * 255 * self.gain * self.light_gain)))


REFRESH = 0.1  # seconds between repeats while the motors should keep running


class Motors:
    """Sends motor commands: on every change, and repeated while running."""

    def __init__(self, node: str, clock=time.monotonic, write=os.write):
        self.fd = os.open(node, os.O_WRONLY | os.O_NONBLOCK) if node else -1
        self.clock, self.write = clock, write
        self.last: tuple[int, int] | None = None
        self.sent_at = 0.0

    def set(self, heavy: int, light: int) -> None:
        now = self.clock()
        running = heavy > 0 or light > 0
        if (heavy, light) == self.last and not (running and now - self.sent_at >= REFRESH):
            return
        self.write(self.fd, packet(heavy, light))
        self.last, self.sent_at = (heavy, light), now

    def close(self) -> None:
        try:
            os.write(self.fd, packet(0, 0))
        except OSError:
            pass
        try:
            os.close(self.fd)
        except OSError:
            pass


def buzz(node: str, heavy: int, light: int, seconds: float = 0.5) -> None:
    """A test buzz for the app."""
    m = Motors(node)
    try:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            m.set(heavy, light)
            time.sleep(REFRESH / 2)
    finally:
        m.close()


class EvdevMotors:
    """Rumble for any gamepad Linux drives (Xbox, PlayStation, Switch Pro…), through its
    input device: the same set() and close() as Motors. One rumble effect is kept on the
    device and changed in place; while it runs it's played again before it ends."""

    LENGTH_MS = 300  # each play lasts this long: a stuck driver can't leave it buzzing

    def __init__(self, dev, clock=time.monotonic) -> None:
        self.dev, self.clock = dev, clock
        self.id = -1
        self.last: tuple[int, int] | None = None
        self.sent_at = 0.0

    def set(self, heavy: int, light: int) -> None:
        from evdev import ecodes, ff
        now = self.clock()
        running = heavy > 0 or light > 0
        if (heavy, light) == self.last and not (running and now - self.sent_at >= REFRESH):
            return
        if not running:
            if self.id >= 0:
                self.dev.write(ecodes.EV_FF, self.id, 0)
        else:
            h, li = (max(0, min(255, int(v))) * 257 for v in (heavy, light))
            effect = ff.Effect(ecodes.FF_RUMBLE, self.id, 0, ff.Trigger(0, 0),
                               ff.Replay(self.LENGTH_MS, 0),
                               ff.EffectType(ff_rumble_effect=ff.Rumble(strong_magnitude=h,
                                                                        weak_magnitude=li)))
            self.id = self.dev.upload_effect(effect)  # (a new one, or this one changed)
            self.dev.write(ecodes.EV_FF, self.id, 1)
        self.last, self.sent_at = (heavy, light), now

    def close(self) -> None:
        if self.id < 0:
            return
        try:
            from evdev import ecodes
            self.dev.write(ecodes.EV_FF, self.id, 0)
            self.dev.erase_effect(self.id)
        except OSError:
            pass
        self.id = -1
