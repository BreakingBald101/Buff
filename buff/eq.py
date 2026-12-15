"""A 10-band equalizer (with virtual surround and night mode), made with PipeWire's
filter-chain, for whatever the person listens on.

When it's on, Buff runs a small PipeWire process (a systemd user unit, so restarting the
driver doesn't cut the sound) that adds a sound device, "Buff sound". Its output goes to
the output in use: speakers, a Bluetooth headset, the controller's headset. Buff makes it
the default sound device and, when the person picks another output (or a headset is
plugged into the controller), moves its output there: see driver.follow_sound.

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
DESCRIPTION = "Buff sound"
OUT = NODE + "_out"  # its output: the stream into the real speakers or headphones
Q = 1.41  # one octave wide
MARK = "# buff-eq layout 4"  # changes when the layout does, so an old one is replaced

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


HRIR = Path(__file__).with_name("hrir")  # SADIE II head responses: see hrir/NOTICE
# 7.1 speakers, in the order games send them, and the head response for each (the LFE
# channel plays from the front centre, a little quieter)
SPEAKERS = (("FL", "front_left", 1.0), ("FR", "front_right", 1.0), ("FC", "centre", 1.0),
            ("LFE", "centre", 0.5), ("RL", "rear_left", 1.0), ("RR", "rear_right", 1.0),
            ("SL", "side_left", 1.0), ("SR", "side_right", 1.0))
NIGHT = {"RMS/peak": 0.5, "Attack time (ms)": 10.0, "Release time (ms)": 250.0,
         "Threshold level (dB)": -26.0, "Ratio (1:n)": 4.0, "Knee radius (dB)": 6.0,
         "Makeup gain (dB)": 9.0}  # loud parts squeezed, quiet parts raised

LADSPA_DIRS = [*(os.environ.get("LADSPA_PATH", "").split(":")), "/usr/lib64/ladspa",
               "/usr/lib/ladspa", "/usr/lib/x86_64-linux-gnu/ladspa", "/usr/local/lib/ladspa"]
COMPRESSOR = "sc4_1882"  # from the swh plugins
NOISE = "librnnoise_ladspa"  # from noise-suppression-for-voice
INSTALL = {  # what to install for the plugins, by system
    "fedora": "sudo dnf install ladspa-swh-plugins ladspa-noise-suppression-for-voice",
    "arch": "sudo pacman -S swh-plugins noise-suppression-for-voice",
    "debian": "sudo apt install swh-plugins (the noise filter: see "
              "github.com/werman/noise-suppression-for-voice)",
}


def plugin(name: str) -> str | None:
    """Where a LADSPA plugin is installed, or None."""
    for d in LADSPA_DIRS:
        if d and (Path(d) / f"{name}.so").exists():
            return str(Path(d) / f"{name}.so")
    return None


PACKAGES = {  # the plugins' packages, for the app's Install button: one at a time, so a
    # system without one (plain Fedora has no noise filter package) still gets the other
    "fedora": ["sh", "-c", "for p in ladspa-swh-plugins ladspa-noise-suppression-for-voice; "
               "do dnf install -y $p; done; true"],
    "arch": ["sh", "-c", "for p in swh-plugins noise-suppression-for-voice; "
             "do pacman -S --needed --noconfirm $p; done; true"],
}


def system() -> str:
    try:
        text = Path("/etc/os-release").read_text().lower()
    except OSError:
        return ""
    return next((k for k in ("fedora", "arch", "debian") if k in text), "")


def install_command() -> list[str] | None:
    """What the app runs (through pkexec, which asks for the password) to install the
    plugins, or None where it doesn't know the packages."""
    return PACKAGES.get(system())


def install_hint() -> str:
    try:
        text = Path("/etc/os-release").read_text().lower()
    except OSError:
        text = ""
    for key in ("fedora", "arch", "debian"):
        if key in text:
            return INSTALL[key]
    return INSTALL["fedora"]


def layout(surround: bool, night: bool) -> str:
    """What the running chain is made of: a different layout needs a restart."""
    return f"{MARK} surround={int(surround)} night={int(night)}"


def _band(side: str, i: int, gain: float) -> str:
    label = "bq_lowshelf" if i == 0 else "bq_highshelf" if i == len(BANDS) - 1 else "bq_peaking"
    return (f'{{ type = builtin name = band{side}{i} label = {label} '
            f'control = {{ "Freq" = {BANDS[i]:.1f} "Q" = {Q} "Gain" = {gain:.2f} }} }}')


def config(gains, headset_sink: str, surround: bool = False, night: bool = False) -> str:
    """The sound chain into `headset_sink` (any output): optional virtual surround (8
    channels in, both ears out), the equalizer for each ear, and optional night mode (a
    compressor)."""
    g = clamp(gains)
    nodes, links = [], []
    for side in "LR":
        nodes.append('{ type = builtin name = pre%s label = mixer control = { "Gain 1" = %.4f } }'
                     % (side, preamp(g)))
        nodes += [_band(side, i, x) for i, x in enumerate(g)]
        links.append(f'{{ output = "pre{side}:Out" input = "band{side}0:In" }}')
        links += [f'{{ output = "band{side}{i}:Out" input = "band{side}{i + 1}:In" }}'
                  for i in range(len(BANDS) - 1)]
    last = {"L": f"bandL{len(BANDS) - 1}:Out", "R": f"bandR{len(BANDS) - 1}:Out"}
    if surround:
        inputs = []
        mix = {"L": [], "R": []}
        for k, (ch, name, gain) in enumerate(SPEAKERS):
            nodes.append(f"{{ type = builtin name = in{ch} label = copy }}")
            inputs.append(f'"in{ch}:In"')
            for side, chan in (("L", 0), ("R", 1)):
                nodes.append(f'{{ type = builtin name = hrir{ch}{side} label = convolver '
                             f'config = {{ filename = "{HRIR / (name + ".wav")}" channel = {chan} }} }}')
                links.append(f'{{ output = "in{ch}:Out" input = "hrir{ch}{side}:In" }}')
                links.append(f'{{ output = "hrir{ch}{side}:Out" input = "mix{side}:In {k + 1}" }}')
                mix[side].append(f'"Gain {k + 1}" = {gain * 0.7:.2f}')
        for side in "LR":
            nodes.append(f'{{ type = builtin name = mix{side} label = mixer '
                         f'control = {{ {" ".join(mix[side])} }} }}')
            links.append(f'{{ output = "mix{side}:Out" input = "pre{side}:In 1" }}')
        channels, positions = 8, " ".join(ch for ch, _, _ in SPEAKERS)
    else:
        inputs = ['"preL:In 1"', '"preR:In 1"']
        channels, positions = 2, "FL FR"
    if night:
        controls = " ".join(f'"{k}" = {v}' for k, v in NIGHT.items())
        nodes.append(f'{{ type = ladspa name = night plugin = "{plugin(COMPRESSOR) or COMPRESSOR}" '
                     f'label = sc4 control = {{ {controls} }} }}')
        links.append(f'{{ output = "{last["L"]}" input = "night:Left input" }}')
        links.append(f'{{ output = "{last["R"]}" input = "night:Right input" }}')
        outputs = ['"night:Left output"', '"night:Right output"']
    else:
        outputs = [f'"{last["L"]}"', f'"{last["R"]}"']
    pad = "\n                    "
    return f"""# Written by Buff: its sound chain. Changes are lost; use Buff's app.
{layout(surround, night)}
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
                nodes = [{pad}{pad.join(nodes)}
                ]
                links = [{pad}{pad.join(links)}
                ]
                inputs = [ {" ".join(inputs)} ]
                outputs = [ {" ".join(outputs)} ]
            }}
            capture.props = {{
                node.name   = "{NODE}"
                media.class = Audio/Sink
                audio.channels = {channels}
                audio.position = [ {positions} ]
            }}
            playback.props = {{
                node.name   = "{OUT}"
                node.passive = true
                audio.channels = 2
                audio.position = [ FL FR ]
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
        from buff.audio import plain_env
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                           env=plain_env(), errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def current(surround: bool = False, night: bool = False) -> bool:
    """Whether the running chain was made with this layout (by this version, with the
    same surround and night mode choices)."""
    try:
        return layout(surround, night) + "\n" in CONF.read_text()
    except OSError:
        return False


def running() -> bool:
    return (_run("systemctl", "--user", "is-active", UNIT) or "").strip() == "active"


def start(gains, headset_sink: str, surround: bool = False, night: bool = False) -> bool:
    """Start (or restart) the sound chain in front of the headset."""
    stop()
    CONF.write_text(config(gains, headset_sink, surround, night))
    return _run("systemd-run", "--user", f"--unit={UNIT}", "--collect", "--quiet",
                "--description=Buff: headset equalizer", "pipewire", "-c", str(CONF)) is not None


def target() -> str | None:
    """The output the running chain feeds (None: not running, or not connected)."""
    from buff import audio
    stream = next((i for i in audio._list("sink-inputs")
                   if (i.get("properties") or {}).get("node.name") == OUT), None)
    if stream is None:
        return None
    return next((d.get("name") for d in audio._list("sinks") if d.get("index") == stream.get("sink")),
                None)


def retarget(sink_name: str) -> bool:
    """Send the running chain's sound to another output, without a restart."""
    from buff import audio
    stream = next((i for i in audio._list("sink-inputs")
                   if (i.get("properties") or {}).get("node.name") == OUT), None)
    if stream is None:
        return False
    _run("pactl", "move-sink-input", str(stream["index"]), sink_name)
    return target() == sink_name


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
    params = [f'"pre{side}:Gain 1" {preamp(g):.4f}' for side in "LR"] + [
        f'"band{side}{i}:Gain" {x:.2f}' for side in "LR" for i, x in enumerate(g)]
    return _run("pw-cli", "set-param", str(nid), "Props",
                "{ params = [ " + " ".join(params) + " ] }") is not None
