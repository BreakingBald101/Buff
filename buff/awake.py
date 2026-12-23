"""Keep a wireless controller awake while its headset is in use.

The controller's own sleep timer counts only buttons and sticks: in a call or watching a
video with the controller put down, it switched itself off after its time, and the
headset plugged into it went with it. So while the headset is in use Buff turns the
timer off, and puts the setting's timer back once the headset has gone unused for that
long. (Put back then, the controller either sleeps at once or starts counting afresh;
either is right, as nothing has used it all that time.)

In use means: a voice chat is playing to the headset (a quiet call still counts), or
another app is (not paused) and real sound came through in the last minute. A game left
in a silent menu, or a stream a browser keeps open, doesn't count.
"""

from __future__ import annotations

import logging
import threading
import time

from buff import audio

log = logging.getLogger("buff")

CHECK_EVERY = 5.0  # seconds between looks at what's playing
HEARD = 0.01  # a peak above this (about -40 dB) is sound, below it silence
SOUND_COUNTS = 60.0  # seconds a sound, or a call, keeps counting as "in use"
CHUNK = 1600  # bytes: 100 ms of 8 kHz 16-bit mono


class HeadsetWatch:
    """Notices when the headset was last in use. tick() is cheap and runs on the
    driver's loop; the looking and listening run on their own threads."""

    def __init__(self, clock=time.monotonic, use=audio.headset_use,
                 recorder=audio.sound_recorder, find=audio.sink, start=None):
        self.clock, self.use, self.recorder, self.find = clock, use, recorder, find
        self.start = start or (lambda fn, *a: threading.Thread(target=fn, args=a, daemon=True).start())
        self.used_at: float | None = None  # when it was last in use (clock time)
        self.next = 0.0
        self.checking = False
        self.proc = None  # the recorder, while an app other than a chat plays
        self.proc_for: str | None = None
        self.lock = threading.Lock()

    def tick(self, now: float, node: str | None) -> None:
        """node: the controller's (its headset is found from it, off the driver's loop)."""
        if now < self.next or self.checking:
            return
        self.next = now + CHECK_EVERY
        self.checking = True
        self.start(self.check, node)

    def check(self, node: str | None) -> None:
        try:
            headset = self.find(node)
            chat, other = self.use(headset) if headset else (False, False)
            if chat:
                self.used_at = self.clock()
            if other and headset:
                self.listen(headset)
            else:
                self.stop()
        except Exception:  # noqa: BLE001 - a sound system hiccup mustn't stop the driver
            log.debug("couldn't see what the headset is playing", exc_info=True)
        finally:
            self.checking = False

    def listen(self, headset: str) -> None:
        with self.lock:
            if self.proc and self.proc.poll() is None and self.proc_for == headset:
                return
        self.stop()
        proc = self.recorder(headset)
        if proc is None:
            return
        with self.lock:
            self.proc, self.proc_for = proc, headset
        self.start(self.hear, proc)

    def hear(self, proc) -> None:
        """Read the recording until it ends; any real sound marks the headset in use."""
        try:
            while True:
                chunk = proc.stdout.read(CHUNK)
                if not chunk:
                    return
                if audio.peak(chunk) > HEARD:
                    self.used_at = self.clock()
        except (OSError, ValueError):  # (closed while reading: stopped)
            return

    def stop(self) -> None:
        with self.lock:
            proc, self.proc, self.proc_for = self.proc, None, None
        if proc is None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=1)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass

    def in_use(self, now: float) -> bool:
        return self.used_at is not None and now - self.used_at < SOUND_COUNTS

    def unused_for(self, now: float) -> float:
        """Seconds since the headset was last in use (forever if never)."""
        return float("inf") if self.used_at is None else now - self.used_at
