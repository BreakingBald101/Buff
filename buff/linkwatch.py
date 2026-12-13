"""How good the wireless connection is. The controller doesn't report its signal strength,
so Buff times a tiny keep-alive message every few seconds instead: with a strong signal
the answer comes back in well under 150 ms; as the signal weakens, answers come late or
not at all. The last minute or so of answers gives the bars.

It runs on its own thread with its own handle on the command channel, so the controls
never wait for it.
"""

from __future__ import annotations

import collections
import statistics
import threading
import time

from buff import control

EVERY = 3.0      # seconds between keep-alives
WINDOW = 20      # answers to judge by (about a minute)
SLOW = 200.0     # ms: an answer this late means a struggling link


def bars(samples: list[float | None]) -> int | None:
    """3 good, 2 fair, 1 weak; None while there's too little to go on. A sample is the
    answer's time in ms, or None if it didn't come."""
    if len(samples) < 3:
        return None
    missed = sum(1 for s in samples if s is None)
    slow = sum(1 for s in samples if s is not None and s > SLOW)
    answered = [s for s in samples if s is not None]
    typical = statistics.median(answered) if answered else None
    if missed >= 2 or typical is None or typical > 250 or slow >= len(samples) // 3:
        return 1
    if missed or slow >= 2:
        return 2
    return 3


WORDS = {3: "strong", 2: "fair", 1: "weak"}


class LinkWatch:
    def __init__(self, node: str) -> None:
        self.node = node
        self.samples: collections.deque[float | None] = collections.deque(maxlen=WINDOW)
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True, name="buff-signal")

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stopping.set()

    def run(self) -> None:
        try:
            ch = control.Commands(self.node, control.LINK["wireless"])
        except OSError:
            return
        try:
            while not self.stopping.wait(EVERY):
                t = time.perf_counter()
                try:
                    ch.request([control.KEEPALIVE])
                    self.samples.append((time.perf_counter() - t) * 1000)
                except control.CommandError:
                    self.samples.append(None)
                except OSError:
                    return  # the receiver's gone; the session ends too
        finally:
            ch.close()

    def summary(self) -> dict | None:
        s = list(self.samples)
        b = bars(s)
        if b is None:
            return None
        answered = [x for x in s if x is not None]
        return {"bars": b, "words": WORDS[b], "ms": round(statistics.median(answered)) if answered else None,
                "missed": sum(1 for x in s if x is None), "of": len(s)}
