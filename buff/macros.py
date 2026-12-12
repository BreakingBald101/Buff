"""Macros in plain words, and recording one from the controller.

A macro is stored as text, e.g. "A 60, B+X 120, wait 200, key:F5 50": each step is some
buttons held for some milliseconds, or a pause. These helpers turn that into words a
person can read, and turn a recording of real button presses into steps.
"""

from __future__ import annotations

from buff import tuning

Step = tuple[frozenset[str], int]

NAMES = {
    "A": "A", "B": "B", "X": "X", "Y": "Y", "LB": "left bumper", "RB": "right bumper",
    "LT": "left trigger", "RT": "right trigger", "LS": "left stick click",
    "RS": "right stick click", "DUP": "d-pad up", "DDOWN": "d-pad down",
    "DLEFT": "d-pad left", "DRIGHT": "d-pad right", "VIEW": "View", "MENU": "Menu",
    "HOME": "Guide",
}
ORDER = list(NAMES)  # how buttons in one step are listed
RECORDABLE = set(NAMES)
SHORTEST, LONGEST = 10, 5000  # ms a step may last (what the driver accepts)
MAX_STEPS = 40


def name(target: str) -> str:
    if target.startswith(tuning.KEY_PREFIX):
        return f"{target[len(tuning.KEY_PREFIX):]} key"
    return NAMES.get(target, target)


def _sorted(names: frozenset[str]) -> list[str]:
    return sorted(names, key=lambda n: (ORDER.index(n) if n in ORDER else 99, n))


def seconds(ms: int) -> str:
    return f"{ms / 1000:.2f}".rstrip("0").rstrip(".") + " s"


def step_words(step: Step) -> str:
    names, ms = step
    if not names:
        return f"wait {seconds(ms)}"
    return " + ".join(name(n) for n in _sorted(names)) + f" ({seconds(ms)})"


def describe(text: str) -> str:
    """'A 60, wait 200, B+X 120' -> 'A (0.06 s) → wait 0.2 s → B + X (0.12 s)'."""
    steps = tuning.parse_macro(text)
    if steps is None:
        return "Not understood: open it to fix"
    if not steps:
        return "Not set"
    total = sum(ms for _n, ms in steps)
    return " → ".join(step_words(s) for s in steps) + f"   ·   {seconds(total)} in all"


def to_text(steps: list[Step]) -> str:
    parts = []
    for names, ms in steps:
        ms = max(SHORTEST, min(LONGEST, int(round(ms / 10) * 10)))
        parts.append(("+".join(_sorted(names)) if names else "wait") + f" {ms}")
    return ", ".join(parts)


def from_recording(frames: list[tuple[float, frozenset[str]]], end: float) -> list[Step]:
    """Turn what the controller sent (times in seconds, and the buttons held from then on)
    into steps. Brief in-between moments, like pressing two buttons "together" a few
    milliseconds apart, are folded into the next step."""
    segments: list[list] = []  # [buttons, start]
    for t, held in frames:
        held = frozenset(n for n in held if n in RECORDABLE)
        if segments and segments[-1][0] == held:
            continue
        if not segments and not held:
            continue  # nothing pressed yet: the macro starts at the first press
        segments.append([held, t])
    if not segments:
        return []
    steps: list[Step] = []
    for i, (held, start) in enumerate(segments):
        stop = segments[i + 1][1] if i + 1 < len(segments) else end
        ms = (stop - start) * 1000
        if ms < 30 and i + 1 < len(segments):
            segments[i + 1][1] = start  # fold the blip into what comes next
            continue
        steps.append((held, round(ms)))
    while steps and not steps[-1][0]:
        steps.pop()  # a pause at the end does nothing
    return steps[:MAX_STEPS]
