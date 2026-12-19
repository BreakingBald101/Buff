"""The headset mic's noise filter (RNNoise) and voice changer, through PipeWire's
filter-chain.

When it's on, Buff runs a small PipeWire process (systemd user unit "buff-mic") that
takes the controller's mic, removes steady background noise (fans, keyboards, hum), and
offers the result as a new mic, "Buff clean mic", which becomes the default. It needs
the noise-suppression-for-voice plugin (eq.install_hint() says how to get it).
"""

from __future__ import annotations

from pathlib import Path
import threading

from buff import eq

UNIT = "buff-mic"
NODE = "buff_mic"
DESCRIPTION = "Buff clean mic"
CONF = eq.CONF.with_name("buff-mic.conf")
MARK = "# buff-mic layout 6"
MIX = "buff_mic_mix"  # a hidden mixer: the filtered mic and the soundboard play into it,
                      # and "Buff clean mic" (NODE) records from it


def threshold(sensitivity: float) -> int:
    """RNNoise takes a minimum speech probability between 0 and 99 percent."""
    return max(0, min(99, round(100 * (1 - sensitivity))))


SPEECH_COMPRESSOR = "sc4m_1916"
AM_PITCH = "am_pitchshift_1433"
FAST_PITCH = "pitch_scale_1193"
PITCH = "pitch_scale_1194"   # all from the swh plugins
RINGMOD = "ringmod_1188"
CRUSH = "decimator_1202"
CHORUS = "multivoice_chorus_1201"

# Voices: (name shown, the effects in order). Each effect: (kind, plugin, label, controls)
VOICES: dict[str, tuple[str, list]] = {
    "off": ("Off", []),
    "deep": ("Deep", [
        ("ladspa", PITCH, "pitchScaleHQ", {"Pitch co-efficient": 0.90}),
        ("builtin", None, "bq_peaking", {"Freq": 180, "Q": 0.8, "Gain": 2.5}),
        ("ladspa", SPEECH_COMPRESSOR, "sc4m", {
            "RMS/peak": 0.8, "Attack time (ms)": 3, "Release time (ms)": 140,
            "Threshold level (dB)": -18, "Ratio (1:n)": 3, "Knee radius (dB)": 4,
            "Makeup gain (dB)": 9})]),
    "high": ("High", [("ladspa", PITCH, "pitchScaleHQ", {"Pitch co-efficient": 1.16})]),
    "chipmunk": ("Chipmunk", [("ladspa", PITCH, "pitchScaleHQ", {"Pitch co-efficient": 1.50})]),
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


def layout(noise: bool, voice: str, pitch: float, monitor: bool = False, sensitivity: float = 0.5) -> str:
    return f"{MARK} noise={int(noise)} voice={voice} pitch={pitch:g} monitor={int(monitor)} vad={threshold(sensitivity) if noise else 0}"


def _effects(voice: str, pitch: float, monitor: bool):
    """Resolve each plugin and its controls without modifying the shared presets."""
    for kind, plug, label, controls in VOICES.get(voice, VOICES["off"])[1]:
        if plug == SPEECH_COMPRESSOR and not eq.plugin(plug):
            continue
        if plug == PITCH:
            ratio = max(0.5, min(2.0, pitch)) if voice == "custom" else controls["Pitch co-efficient"]
            if ratio == 1:
                continue
            # The short FFT shifter can move low fundamentals to the wrong harmonic
            # when raising pitch. Use a time-domain shifter or the high resolution FFT.
            if ratio > 1 and eq.plugin(AM_PITCH):
                yield kind, AM_PITCH, "amPitchshift", {"Pitch shift": ratio, "Buffer size": 6}
                # Leave headroom when switching from the quieter FFT presets.
                yield "builtin", None, "mixer", {"Gain 1": 0.5}
                continue
            if monitor and ratio < 1 and eq.plugin(FAST_PITCH):
                plug, label = FAST_PITCH, "pitchScale"
            controls = {"Pitch co-efficient": ratio}
        yield kind, plug, label, controls
    if (voice in ("monster", "alien") or (voice == "custom" and pitch < 1)) and eq.plugin(SPEECH_COMPRESSOR):
        yield "ladspa", SPEECH_COMPRESSOR, "sc4m", {
            "RMS/peak": 0.8, "Attack time (ms)": 3, "Release time (ms)": 140,
            "Threshold level (dB)": -18, "Ratio (1:n)": 3, "Knee radius (dB)": 4,
            "Makeup gain (dB)": 5}


def _chain(noise: bool, voice: str, pitch: float, monitor: bool = False, sensitivity: float = 0.5) -> list[tuple[str, str, str, str]]:
    """The filter nodes as text, with each one's (input, output) port."""
    nodes: list[tuple[str, str, str, str]] = []
    if noise and available():
        # RNNoise normally buffers 100 ms so it can restore the start of words.
        # During live monitoring that makes the headset sound like an echo.
        grace = ' "Retroactive VAD Grace (ms)" = 0' if monitor else ""
        nodes.append(("rnnoise", f'type = ladspa name = rnnoise plugin = "{eq.plugin(eq.NOISE)}" '
                      f'label = noise_suppressor_mono control = {{ "VAD Threshold (%)" = '
                      f'{threshold(sensitivity)} "VAD Grace Period (ms)" = 200{grace} }}', "Input", "Output"))
    effects = _effects(voice, pitch, monitor) if voices_available() else []
    for i, (kind, plug, label, controls) in enumerate(effects):
        ctl = " ".join(f'"{k}" = {v}' for k, v in controls.items())
        name = f"fx{i}"
        if kind == "builtin":
            nodes.append((name, f"type = builtin name = {name} label = {label} "
                          f"control = {{ {ctl} }}", "In 1" if label == "mixer" else "In", "Out"))
        else:
            nodes.append((name, f'type = ladspa name = {name} plugin = "{eq.plugin(plug)}" '
                          f"label = {label} control = {{ {ctl} }}", "Input", "Output"))
    if not nodes:  # nothing to do: a plain pass-through
        nodes.append(("pass", "type = builtin name = pass label = copy", "In", "Out"))
    return nodes


def config(mic: str, noise: bool = True, voice: str = "off", pitch: float = 1.0, monitor: bool = False, sensitivity: float = 0.5) -> str:
    nodes = _chain(noise, voice, pitch, monitor, sensitivity)
    links = "\n".join(
        f'                    {{ output = "{a[0]}:{a[3]}" input = "{b[0]}:{b[2]}" }}'
        for a, b in zip(nodes, nodes[1:]))
    body = "\n".join(f"                    {{ {n[1]} }}" for n in nodes)
    return f"""# Written by Buff: the headset mic's filter and voice. Changes are lost; use Buff's app.
{layout(noise, voice, pitch, monitor, sensitivity)}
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


def current(noise: bool = True, voice: str = "off", pitch: float = 1.0, monitor: bool = False, sensitivity: float = 0.5) -> bool:
    try:
        return layout(noise, voice, pitch, monitor, sensitivity) in CONF.read_text().splitlines()
    except OSError:
        return False


def _modules() -> list[str]:
    """Buff's mixer and clean-mic modules, by id."""
    out = eq._run("pactl", "list", "modules", "short") or ""
    return [line.split()[0] for line in out.splitlines()
            if f"sink_name={MIX}" in line or f"source_name={NODE} " in line + " "]


def start(mic: str, noise: bool = True, voice: str = "off", pitch: float = 1.0, monitor: bool = False, sensitivity: float = 0.5) -> bool:
    from buff import audio
    # Keep the virtual mic and its mixer connected when changing effects mid-call.
    if len(_modules()) == 2 and MIX in audio._names("sinks") and NODE in audio._names("sources"):
        eq._run("systemctl", "--user", "stop", UNIT)
    else:
        stop()
        if eq._run("pactl", "load-module", "module-null-sink", f"sink_name={MIX}", "channel_map=mono",
                   'sink_properties=device.description="Buff mic mixer"') is None:
            return False
        if eq._run("pactl", "load-module", "module-remap-source", f"master={MIX}.monitor",
                   f"source_name={NODE}", "channel_map=mono",
                   f'source_properties=device.description="{DESCRIPTION}"') is None:
            stop()
            return False
    CONF.write_text(config(mic, noise, voice, pitch, monitor, sensitivity))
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


BUILTIN_SOUNDS = Path(__file__).with_name("sounds")


def _clips(folder: Path) -> list[str]:
    try:
        return sorted(p.name for p in folder.iterdir() if not p.name.startswith(".")
                      and p.suffix.lower() in SOUND_TYPES and not p.is_symlink() and p.is_file())
    except OSError:
        return []


def sounds() -> list[str]:
    """Keep imported clips first, including any existing same-name bindings."""
    return list(dict.fromkeys(_clips(sounds_dir()) + _clips(BUILTIN_SOUNDS)))


def sound_path(name: str) -> Path | None:
    if not name or name.startswith(".") or "/" in name or chr(0) in name:
        return None
    if Path(name).suffix.lower() in SOUND_TYPES:
        for folder in (sounds_dir(), BUILTIN_SOUNDS):
            path = folder / name
            if not path.is_symlink() and path.is_file():
                return path
    return None


def play(name: str, headset: str | None, volume: float = 1.0, *, to_mic: bool = True) -> bool:
    """Run on an audio worker. A preview can only go to a playback device."""
    import subprocess
    from buff import audio
    path = sound_path(name)
    if not path:
        return False
    targets = [MIX] if to_mic else []
    # Monitoring Buff clean mic already plays the mix in the headset.
    if headset and headset != MIX and not (to_mic and audio._monitor_stream(NODE, headset)):
        targets.append(headset)
    vol = f"{max(0.0, min(2.0, volume)):.2f}"
    jobs = []
    for target in targets:
        try:
            jobs.append(subprocess.Popen(
                ["pw-play", f"--target={target}", f"--volume={vol}", "--properties",
                 "node.name=buff_soundboard node.dont-fallback=true node.dont-reconnect=true",
                 str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True))
        except OSError:
            continue
    results = [job.wait() for job in jobs]
    return bool(targets) and len(results) == len(targets) and not any(results)

# Keep rapid presses from creating unbounded threads or playback processes.
_playing = threading.BoundedSemaphore(4)


def play_async(job):
    from buff import audio
    if not _playing.acquire(blocking=False):
        return False

    def run():
        try:
            job()
        finally:
            _playing.release()

    try:
        audio.background(run)
    except RuntimeError:
        _playing.release()
        return False
    return True
