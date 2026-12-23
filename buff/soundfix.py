"""Bring the controller's headset back when the sound system has lost it.

When the headset's mode (its "profile" in the sound settings) changes while the device is
still busy, the sound system can fail to make its output or mic and never tries again: the
mode says there's an output, and there is none. Setting the same mode again does nothing;
off and on again does. Buff does that by itself (Repair), and never touches a mode or an
output the person chose. "Fix my sound" in the Quick Menu (fix) does more, as it's asked for.
"""

from __future__ import annotations

import logging
import re
import time

from buff import audio, micfilter

log = logging.getLogger("buff")
CARD_PREFIX = "alsa_card.usb-Scuf_Gaming_"


def cards(text: str | None = None) -> dict[str, dict]:
    """The sound cards from `pactl list cards`: name -> {"active", "profiles"}, each profile
    with its numbers of outputs and mics and its priority."""
    if text is None:
        text = audio._run("pactl", "list", "cards") or ""
    found: dict[str, dict] = {}
    card: dict = {}
    for line in text.splitlines():
        if m := re.match(r"\tName: (.+)$", line):
            card = found[m.group(1).strip()] = {"active": None, "profiles": {}}
        elif m := re.match(r"\tActive Profile: (.+)$", line):
            card["active"] = m.group(1).strip()
        elif m := re.match(r"\t\t(\S+): .*\(sinks: (\d+), sources: (\d+), priority: (\d+)", line):
            card["profiles"][m.group(1)] = tuple(int(n) for n in m.groups()[1:])
    return found


def headset_card() -> tuple[str, dict] | None:
    """The sound card of the controller whose headset counts."""
    found = {n: c for n, c in cards().items() if n.startswith(CARD_PREFIX)}
    name = audio._pick("cards", list(found), None)
    return (name, found[name]) if name in found else None


def missing(name: str, card: dict) -> list[str]:
    """What the card's mode should give and the sound system hasn't got: "output", "mic"."""
    sinks, sources, _ = card["profiles"].get(card["active"], (0, 0, 0))
    base = name.removeprefix("alsa_card.")
    out = []
    if sinks and not any(n.startswith(f"alsa_output.{base}.") for n in audio._names("sinks")):
        out.append("output")
    if sources and not any(n.startswith(f"alsa_input.{base}.") for n in audio._names("sources")):
        out.append("mic")
    return out


def full_mode(card: dict) -> str | None:
    """The mode with both sound and mic: the one in use if it has both, else the best."""
    both = {p: v for p, v in card["profiles"].items() if v[0] and v[1] and p != "pro-audio"}
    if card["active"] in both:
        return card["active"]
    return max(both, key=lambda p: both[p][2], default=None)


def restart_card(name: str, mode: str, sleep=time.sleep) -> bool:
    """Switch the card off and on again in `mode`. True when all of it is there."""
    chosen = {k: (audio._chosen_before(k) or [None])[0] for k in ("sink", "source")}
    audio._run("pactl", "set-card-profile", name, "off")
    sleep(1.0)  # (the device has to be let go first: that's what went wrong)
    if audio._run("pactl", "set-card-profile", name, mode) is None:
        return False
    for _ in range(12):
        sleep(0.25)
        card = cards().get(name)
        if card and card["active"] == mode and not missing(name, card):
            break
    else:
        return False
    # Whatever the person had chosen is theirs again, if the card's going moved it.
    out = audio.sink() if (chosen["sink"] or "").startswith(audio.SINK_PREFIX) else None
    mic = chosen["source"] if audio.is_ours(chosen["source"]) \
        and chosen["source"] in audio._names("sources") else None
    audio.set_defaults(out, mic)
    return True


class Repair:
    """Watches for a lost headset. A few tries, further and further apart, then it says so."""
    WAITS = (5, 20, 60)

    def __init__(self) -> None:
        self.reset()
        self.no_mic_said = False

    def reset(self) -> None:
        self.tries, self.next_try = 0, 0.0

    def check(self, wants_mic: bool, say, now=time.monotonic, sleep=time.sleep) -> bool:
        """Look, and repair what's lost. True when something was repaired. Runs on the sound
        jobs' thread. wants_mic: Buff's mic features are on. say: tell the person."""
        found = headset_card()
        if not found:
            return False
        name, card = found
        lost = missing(name, card)
        if lost and now() >= self.next_try and self.tries < len(self.WAITS):
            sleep(1.5)  # (it may only now be starting)
            found = headset_card()
            if not found or found[1]["active"] != card["active"]:
                return False  # someone's changing it: look again next time
            lost = missing(*found)
            if lost:
                log.warning("the headset's %s disappeared from the sound system: bringing it back",
                            " and ".join(lost))
                if restart_card(name, card["active"], sleep):
                    self.reset()
                    log.info("the headset is back")
                    say("Your headset's sound dropped out. Buff brought it back.")
                    return True
                self.next_try = now() + self.WAITS[self.tries]
                self.tries += 1
                log.warning("the headset didn't come back (try %d of %d)", self.tries, len(self.WAITS))
                if self.tries == len(self.WAITS):
                    say("Buff couldn't bring your headset's sound back. Turn the controller off and "
                        "on, or try Quick Menu → Sound → Fix my sound.")
        if not lost:
            self.reset()
        sinks, sources, _ = card["profiles"].get(card["active"], (0, 0, 0))
        if sources:
            self.no_mic_said = False
        elif sinks and wants_mic and not self.no_mic_said and full_mode(card):
            self.no_mic_said = True  # (perhaps on purpose: say it once, change nothing)
            say("Your headset is set to sound only, with no mic. To get the mic back: "
                "Quick Menu → Sound → Fix my sound.")
        return False


def fix(rebuild, sleep=time.sleep) -> tuple[bool, str]:
    """ "Fix my sound": the headset and its mic from scratch, the game and the voice chat onto
    them. rebuild: restarts Buff's own mic and sound chains. (worked, what to tell the person)"""
    found = headset_card()
    if not found:
        return False, "Can't find the controller's headset. Turn the controller off and on."
    name, card = found
    mode = full_mode(card)
    if not mode:
        return False, "The controller's sound isn't ready. Turn the controller off and on."
    if not (restart_card(name, mode, sleep) or restart_card(name, mode, sleep)):
        return False, "The headset didn't come back. Turn the controller off and on."
    out, mic = audio.sink(), audio.source()
    if not (out and mic):
        return False, "The headset didn't come back. Turn the controller off and on."
    audio.set_muted("sink", out, False)
    level = audio.volume("sink", out)
    if level is not None and level < 10:
        audio.set_volume("sink", out, 40)
    rebuild()
    heard = micfilter.NODE if micfilter.running() and micfilter.connected(mic) else mic
    audio.set_defaults(out, heard)
    sleep(0.7)  # most apps follow the default; one that's moved is remembered as staying there
    def index(kind: str, device: str):
        return next((d.get("index") for d in audio._list(kind) if d.get("name") == device), None)
    there = index("sinks", out)
    for s in audio._list("sink-inputs"):
        if audio.app_kind(s):
            if there is None or s.get("sink") != there:
                audio._run("pactl", "move-sink-input", str(s["index"]), out)
            if s.get("mute"):
                audio._run("pactl", "set-sink-input-mute", str(s["index"]), "0")
    there = index("sources", heard)
    for s in audio._list("source-outputs"):
        if audio.app_kind(s) == "chat" and (there is None or s.get("source") != there):
            audio._run("pactl", "move-source-output", str(s["index"]), heard)
    if audio.muted("source", mic):  # never unmuted for them: they may not want to be heard
        return True, "Sound fixed. Your mic is muted."
    return True, "Sound fixed: game, chat and mic are on your headset"
