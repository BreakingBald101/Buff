"""The controller's headset and mic: mute, volumes, sidetone and the default device.

Everything goes through PipeWire's PulseAudio commands (pactl) and, for sidetone, the
controller's own ALSA mixer (amixer). Every function fails quietly (None or False) when
the headset isn't there or a command is missing, because the driver must never trip
over audio.

The controller's mixer has two "Headset Playback Volume" controls: index 1 is the
headphones (stereo), index 0 is mono and sits on the mic path with its own switch: the
sidetone, which plays your own voice back quietly so you don't shout.
"""

from __future__ import annotations

import re
import subprocess
import threading

from buff import headset

SINK_PREFIX = "alsa_output.usb-Scuf_Gaming_"
SOURCE_PREFIX = "alsa_input.usb-Scuf_Gaming_"
SIDETONE = "Headset Playback Volume"
SIDETONE_SWITCH = "Headset Playback Switch"


def _run(*args: str, timeout: float = 5) -> str | None:
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def background(fn, *args) -> None:
    """Run an audio command without holding up the controller."""
    threading.Thread(target=fn, args=args, daemon=True).start()


def _names(kind: str) -> list[str]:
    out = _run("pactl", "list", "short", kind) or ""
    return [line.split("\t")[1] for line in out.splitlines() if "\t" in line]


def sink() -> str | None:
    """The controller's headphones, as PipeWire names them."""
    return next((n for n in _names("sinks") if n.startswith(SINK_PREFIX)), None)


def source() -> str | None:
    """The controller's mic (never a sink's monitor)."""
    return next((n for n in _names("sources")
                 if n.startswith(SOURCE_PREFIX) and not n.endswith(".monitor")), None)


def defaults() -> tuple[str | None, str | None]:
    s = _run("pactl", "get-default-sink")
    m = _run("pactl", "get-default-source")
    return (s.strip() if s else None), (m.strip() if m else None)


def set_defaults(sink_name: str | None, source_name: str | None) -> None:
    if sink_name:
        _run("pactl", "set-default-sink", sink_name)
    if source_name:
        _run("pactl", "set-default-source", source_name)


def parse_volume(text: str) -> int | None:
    """'Volume: front-left: 26214 /  40% / ...' -> 40 (the first channel)."""
    m = re.search(r"/\s*(\d+)%", text or "")
    return int(m.group(1)) if m else None


def volume(kind: str, name: str | None) -> int | None:
    """Percent volume of a sink or source ("sink" / "source")."""
    if not name:
        return None
    return parse_volume(_run("pactl", f"get-{kind}-volume", name) or "")


MIC_BOOST_MAX = 300  # percent: the mic can be boosted in software, the headphones can't


def set_volume(kind: str, name: str | None, percent: int) -> None:
    top = MIC_BOOST_MAX if kind == "source" else 100
    if name:
        _run("pactl", f"set-{kind}-volume", name, f"{max(0, min(top, percent))}%")


def muted(kind: str, name: str | None) -> bool | None:
    if not name:
        return None
    out = _run("pactl", f"get-{kind}-mute", name)
    return None if out is None else "yes" in out


def set_muted(kind: str, name: str | None, on: bool) -> None:
    if name:
        _run("pactl", f"set-{kind}-mute", name, "1" if on else "0")


def toggle_mic() -> bool | None:
    """Mute or unmute the controller's mic. Returns the new state: True = muted."""
    mic = source()
    now = muted("source", mic)
    if now is None:
        return None
    set_muted("source", mic, not now)
    return muted("source", mic)


def nudge_volume(step: int) -> int | None:
    """Headset volume up or down by `step` percent (and unmute it). Returns the new %."""
    out = sink()
    now = volume("sink", out)
    if now is None:
        return None
    set_volume("sink", out, now + step)
    set_muted("sink", out, False)
    return volume("sink", out)


# ---- sidetone ------------------------------------------------------------------------

def _amixer(card: int, *args: str) -> str | None:
    return _run("amixer", "-c", str(card), *args)


def sidetone() -> int | None:
    """Sidetone level in percent (0 = off), or None if there's no headset."""
    for card in headset.cards():
        out = _amixer(card, "cget", f"name={SIDETONE_SWITCH},index=0")
        level = _amixer(card, "cget", f"name={SIDETONE},index=0")
        if out is None or level is None:
            continue
        if re.search(r": values=off", out):
            return 0
        values = re.search(r": values=(\d+)", level)
        top = re.search(r"max=(\d+)", level)
        if values and top and int(top.group(1)):
            return max(1, round(100 * int(values.group(1)) / int(top.group(1))))
    return None


def set_sidetone(percent: int) -> bool:
    """0 switches sidetone off; 1-100 sets its level and switches it on."""
    done = False
    for card in headset.cards():
        if percent > 0:
            _amixer(card, "-q", "cset", f"name={SIDETONE},index=0", f"{min(100, percent)}%")
        done = _amixer(card, "-q", "cset", f"name={SIDETONE_SWITCH},index=0",
                       "on" if percent > 0 else "off") is not None or done
    return done


# ---- mic level, for the app's meter --------------------------------------------------

def level_meter(name: str | None) -> subprocess.Popen | None:
    """A raw 8 kHz mono recording of the mic, read by the app to show a level meter."""
    if not name:
        return None
    try:
        return subprocess.Popen(["parec", f"--device={name}", "--raw", "--format=s16le",
                                 "--rate=8000", "--channels=1", "--latency-msec=50"],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return None


def peak(chunk: bytes) -> float:
    """0-1: the loudest sample in a chunk of 16-bit audio."""
    if len(chunk) < 2:
        return 0.0
    import array
    a = array.array("h")
    a.frombytes(chunk[: len(chunk) // 2 * 2])
    return min(1.0, max(abs(min(a)), abs(max(a))) / 32768)
