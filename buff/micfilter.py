"""The headset mic's noise filter (RNNoise) and voice changer, through PipeWire's
filter-chain.

When it's on, Buff runs a small PipeWire process (systemd user unit "buff-mic") that
takes the controller's mic, removes steady background noise (fans, keyboards, hum), and
offers the result as a new mic, "Buff clean mic", which becomes the default. It needs
the noise-suppression-for-voice plugin (eq.install_hint() says how to get it).
"""

from __future__ import annotations

from pathlib import Path

from buff import eq

UNIT = "buff-mic"
NODE = "buff_mic"
DESCRIPTION = "Buff clean mic"
CONF = eq.CONF.with_name("buff-mic.conf")
MARK = "# buff-mic layout 3"
MIX = "buff_mic_mix"  # a hidden mixer: the filtered mic and the soundboard play into it,
                      # and "Buff clean mic" (NODE) records from it
THRESHOLD = 50.0  # percent sure it's a voice before letting sound through

PITCH = "pitch_scale_1194"   # all from the swh plugins
RINGMOD = "ringmod_1188"
CRUSH = "decimator_1202"
CHORUS = "multivoice_chorus_1201"

# Voices: (name shown, the effects in order). Each effect: (kind, plugin, label, controls)
VOICES: dict[str, tuple[str, list]] = {
    "off": ("Off", []),
    "deep": ("Deep", [("ladspa", PITCH, "pitchScaleHQ", {"Pitch co-efficient": 0.78})]),
    "high": ("High", [("ladspa", PITCH, "pitchScaleHQ", {"Pitch co-efficient": 1.35})]),
    "chipmunk": ("Chipmunk", [("ladspa", PITCH, "pitchScaleHQ", {"Pitch co-efficient": 1.85})]),
    "robot": ("Robot", [("ladspa", RINGMOD, "ringmod_1i1o1l",
                         {"Modulation depth (0=none, 1=AM, 2=RM)": 1.6, "Frequency (Hz)": 55.0,
                          "Sine level": 1.0})]),
    "radio": ("Radio", [("builtin", None, "bq_highpass", {"Freq": 450.0, "Q": 0.7}),
                        ("builtin", None, "bq_lowpass", {"Freq": 3000.0, "Q": 0.7}),
                        ("ladspa", CRUSH, "decimator", {"Bit depth": 9.0, "Sample rate (Hz)": 16000.0})]),
    "monster": ("Monster", [("ladspa", PITCH, "pitchScaleHQ", {"Pitch co-efficient": 0.6}),
                            ("ladspa", CHORUS, "multivoiceChorus",
                             {"Number of voices": 3, "Delay base (ms)": 12.0, "Detune (%)": 2.0})]),
    "alien": ("Alien", [("ladspa", PITCH, "pitchScaleHQ", {"Pitch co-efficient": 1.2}),
                        ("ladspa", RINGMOD, "ringmod_1i1o1l",
                         {"Modulation depth (0=none, 1=AM, 2=RM)": 0.8, "Frequency (Hz)": 30.0,
                          "Sine level": 1.0})]),
    "custom": ("Your own pitch", [("ladspa", PITCH, "pitchScaleHQ", {"Pitch co-efficient": 1.0})]),
}


def available() -> bool:
    return eq.plugin(eq.NOISE) is not None


def voices_available() -> bool:
    return all(eq.plugin(x) for x in (PITCH, RINGMOD, CRUSH, CHORUS))


def layout(noise: bool, voice: str, pitch: float) -> str:
    return f"{MARK} noise={int(noise)} voice={voice} pitch={pitch:g}"


def _chain(noise: bool, voice: str, pitch: float) -> list[tuple[str, str]]:
    """The filter nodes as text, with each one's (input, output) port."""
    nodes: list[tuple[str, str, str, str]] = []
    if noise and available():
        nodes.append(("rnnoise", f'type = ladspa name = rnnoise plugin = "{eq.plugin(eq.NOISE)}" '
                      f'label = noise_suppressor_mono control = {{ "VAD Threshold (%)" = '
                      f'{THRESHOLD} "VAD Grace Period (ms)" = 200 }}', "Input", "Output"))
    effects = VOICES.get(voice, VOICES["off"])[1] if voices_available() else []
    for i, (kind, plug, label, controls) in enumerate(effects):
        controls = dict(controls)
        if voice == "custom":
            controls["Pitch co-efficient"] = max(0.5, min(2.0, pitch))
        ctl = " ".join(f'"{k}" = {v}' for k, v in controls.items())
        name = f"fx{i}"
        if kind == "builtin":
            nodes.append((name, f"type = builtin name = {name} label = {label} "
                          f"control = {{ {ctl} }}", "In", "Out"))
        else:
            nodes.append((name, f'type = ladspa name = {name} plugin = "{eq.plugin(plug)}" '
                          f"label = {label} control = {{ {ctl} }}", "Input", "Output"))
    if not nodes:  # nothing to do: a plain pass-through
        nodes.append(("pass", "type = builtin name = pass label = copy", "In", "Out"))
    return nodes


def config(mic: str, noise: bool = True, voice: str = "off", pitch: float = 1.0) -> str:
    nodes = _chain(noise, voice, pitch)
    links = "\n".join(
        f'                    {{ output = "{a[0]}:{a[3]}" input = "{b[0]}:{b[2]}" }}'
        for a, b in zip(nodes, nodes[1:]))
    body = "\n".join(f"                    {{ {n[1]} }}" for n in nodes)
    return f"""# Written by Buff: the headset mic's filter and voice. Changes are lost; use Buff's app.
{layout(noise, voice, pitch)}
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
{body}
                ]
                links = [
{links}
                ]
                inputs = [ "{nodes[0][0]}:{nodes[0][2]}" ]
                outputs = [ "{nodes[-1][0]}:{nodes[-1][3]}" ]
            }}
            audio.rate = 48000
            capture.props = {{
                node.name   = "{NODE}_in"
                node.passive = true
                audio.channels = 1
                audio.position = [ MONO ]
                target.object = "{mic}"
                node.dont-reconnect = true
                node.dont-fallback = true
            }}
            playback.props = {{
                node.name   = "{NODE}_out"
                audio.channels = 1
                audio.position = [ MONO ]
                target.object = "{MIX}"
                node.dont-reconnect = true
            }}
        }}
    }}
]
"""


def running() -> bool:
    return (eq._run("systemctl", "--user", "is-active", UNIT) or "").strip() == "active"


def current(noise: bool = True, voice: str = "off", pitch: float = 1.0) -> bool:
    try:
        return layout(noise, voice, pitch) in CONF.read_text().splitlines()
    except OSError:
        return False


def _modules() -> list[str]:
    """Buff's mixer and clean-mic modules, by id."""
    out = eq._run("pactl", "list", "modules", "short") or ""
    return [line.split()[0] for line in out.splitlines()
            if f"sink_name={MIX}" in line or f"source_name={NODE} " in line + " "]


def start(mic: str, noise: bool = True, voice: str = "off", pitch: float = 1.0) -> bool:
    stop()
    eq._run("pactl", "load-module", "module-null-sink", f"sink_name={MIX}", "channel_map=mono",
            "sink_properties=device.description=\"Buff mic mixer\"")
    eq._run("pactl", "load-module", "module-remap-source", f"master={MIX}.monitor",
            f"source_name={NODE}", "channel_map=mono",
            f"source_properties=device.description=\"{DESCRIPTION}\"")
    CONF.write_text(config(mic, noise, voice, pitch))
    return eq._run("systemd-run", "--user", f"--unit={UNIT}", "--collect", "--quiet",
                   "--description=Buff: headset mic filter and voice",
                   "pipewire", "-c", str(CONF)) is not None


def stop() -> None:
    eq._run("systemctl", "--user", "stop", UNIT)
    for module in reversed(_modules()):
        eq._run("pactl", "unload-module", module)


# ---- soundboard ------------------------------------------------------------------------
def sounds_dir() -> Path:
    from buff import tuning
    return tuning.CONFIG_PATH.parent / "sounds"


SOUND_TYPES = (".wav", ".ogg", ".flac", ".oga", ".opus", ".mp3")


def sounds() -> list[str]:
    """The sound files in Buff's sounds folder, by name (without the folder)."""
    try:
        return sorted(p.name for p in sounds_dir().iterdir()
                      if p.suffix.lower() in SOUND_TYPES and p.is_file())
    except OSError:
        return []


def play(name: str, headset: str | None, volume: float = 1.0) -> bool:
    """Play a sound into the mic (others hear it) and in the headset (so you do too)."""
    path = sounds_dir() / name
    if "/" in name or not path.is_file():
        return False
    import subprocess
    vol = f"{max(0.0, min(2.0, volume)):.2f}"
    targets = [MIX] + ([headset] if headset else [])
    for target in targets:
        try:
            subprocess.Popen(["pw-play", f"--target={target}", f"--volume={vol}", str(path)],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
        except OSError:
            return False
    return True
