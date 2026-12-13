"""A 10-band equalizer for the controller's headset, made with PipeWire's filter-chain.

When it's on, Buff runs a small PipeWire process (a systemd user unit, so restarting the
driver doesn't cut the sound) that adds a sound device, "Buff headset EQ". Its output
goes to the controller's headset; sound sent to it is equalized. Buff makes it the
default sound device and moves anything already playing on the headset over to it.

Slider changes apply live, through pw-cli, without restarting anything.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

BANDS = (31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)  # Hz
LABELS = ("31", "62", "125", "250", "500", "1k", "2k", "4k", "8k", "16k")
LIMIT = 12.0  # dB either way
UNIT = "buff-eq"
NODE = "buff_eq"  # its sound device's name
DESCRIPTION = "Buff headset EQ"
Q = 1.41  # one octave wide
MARK = "# buff-eq layout 2"  # changes when the layout does, so an old one is replaced

PRESETS: dict[str, tuple[float, ...]] = {
    "Flat": (0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    "Bass boost": (6, 5, 4, 2, 0, 0, 0, 0, 0, 0),
    "Footsteps": (-4, -3, -2, 0, 0, 1, 3, 5, 4, 1),
    "Voice and chat": (-4, -3, -1, 0, 2, 3, 4, 3, 1, 0),
    "Music": (4, 3, 1, 0, -1, -1, 0, 2, 3, 3),
    "Movies": (4, 3, 2, 0, -1, 0, 2, 2, 1, 1),
    "Treble boost": (0, 0, 0, 0, 0, 0, 2, 4, 5, 5),
}


def _runtime() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")


CONF = _runtime() / "buff-eq.conf"


def clamp(gains) -> list[float]:
    out = [max(-LIMIT, min(LIMIT, float(g))) for g in list(gains)[: len(BANDS)]]
    return out + [0.0] * (len(BANDS) - len(out))


def preamp(gains) -> float:
    """Turn everything down by the biggest boost, so boosting can't clip."""
    top = max([0.0, *clamp(gains)])
    return 10 ** (-top / 20)


def _band(i: int, gain: float) -> str:
    label = "bq_lowshelf" if i == 0 else "bq_highshelf" if i == len(BANDS) - 1 else "bq_peaking"
    return (f'{{ type = builtin name = band{i} label = {label} '
            f'control = {{ "Freq" = {BANDS[i]:.1f} "Q" = {Q} "Gain" = {gain:.2f} }} }}')


def config(gains, headset_sink: str) -> str:
    g = clamp(gains)
    nodes = ['{ type = builtin name = pre label = mixer control = { "Gain 1" = %.4f } }'
             % preamp(g)] + [_band(i, x) for i, x in enumerate(g)]
    links = ['{ output = "pre:Out" input = "band0:In" }'] + [
        f'{{ output = "band{i}:Out" input = "band{i + 1}:In" }}' for i in range(len(BANDS) - 1)]
    return f"""# Written by Buff: the headset equalizer. Changes are lost; use Buff's app.
{MARK}
context.properties = {{ log.level = 0 }}
context.spa-libs = {{
    audio.convert.* = audioconvert/libspa-audioconvert
    support.*       = support/libspa-support
}}
context.modules = [
    {{ name = libpipewire-module-rt args = {{ }} flags = [ ifexists nofail ] }}
    {{ name = libpipewire-module-protocol-native }}
    {{ name = libpipewire-module-client-node }}
    {{ name = libpipewire-module-adapter }}
    {{ name = libpipewire-module-filter-chain
        args = {{
            node.description = "{DESCRIPTION}"
            media.name       = "{DESCRIPTION}"
            filter.graph = {{
                nodes = [
                    {chr(10).join("                    " + n for n in nodes).lstrip()}
                ]
                links = [
                    {chr(10).join("                    " + x for x in links).lstrip()}
                ]
                # one way in and one way out, so it's copied for each channel (left and
                # right); without this the turn-down's 8 inputs leave it silent
                inputs = [ "pre:In 1" ]
                outputs = [ "band{len(BANDS) - 1}:Out" ]
            }}
            audio.channels = 2
            audio.position = [ FL FR ]
            capture.props = {{
                node.name   = "{NODE}"
                media.class = Audio/Sink
            }}
            playback.props = {{
                node.name   = "{NODE}_out"
                node.passive = true
                target.object = "{headset_sink}"
                node.dont-reconnect = true
                node.dont-fallback = true
            }}
        }}
    }}
]
"""


def _run(*args: str, timeout: float = 5) -> str | None:
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def current() -> bool:
    """Whether the running equalizer was made by this version's layout."""
    try:
        return MARK in CONF.read_text()
    except OSError:
        return False


def running() -> bool:
    return (_run("systemctl", "--user", "is-active", UNIT) or "").strip() == "active"


def start(gains, headset_sink: str) -> bool:
    """Start (or restart) the equalizer in front of the headset."""
    stop()
    CONF.write_text(config(gains, headset_sink))
    return _run("systemd-run", "--user", f"--unit={UNIT}", "--collect", "--quiet",
                "--description=Buff: headset equalizer", "pipewire", "-c", str(CONF)) is not None


def stop() -> None:
    _run("systemctl", "--user", "stop", UNIT)


def node_id(dump: str | None = None) -> int | None:
    """PipeWire's id for the equalizer's sound device (where its settings live)."""
    if dump is None:
        dump = _run("pw-dump", "-N") or "[]"
    try:
        objects = json.loads(dump)
    except ValueError:
        return None
    for o in objects:
        props = (o.get("info") or {}).get("props") or {}
        if o.get("type") == "PipeWire:Interface:Node" and props.get("node.name") == NODE:
            return o.get("id")
    return None


def set_live(gains) -> bool:
    """Change the running equalizer's sliders without a restart."""
    nid = node_id()
    if nid is None:
        return False
    g = clamp(gains)
    params = [f'"pre:Gain 1" {preamp(g):.4f}'] + [f'"band{i}:Gain" {x:.2f}' for i, x in enumerate(g)]
    return _run("pw-cli", "set-param", str(nid), "Props",
                "{ params = [ " + " ".join(params) + " ] }") is not None
