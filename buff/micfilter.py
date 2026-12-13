"""A noise filter for the headset mic (RNNoise, through PipeWire's filter-chain).

When it's on, Buff runs a small PipeWire process (systemd user unit "buff-mic") that
takes the controller's mic, removes steady background noise (fans, keyboards, hum), and
offers the result as a new mic, "Buff clean mic", which becomes the default. It needs
the noise-suppression-for-voice plugin (eq.install_hint() says how to get it).
"""

from __future__ import annotations

from buff import eq

UNIT = "buff-mic"
NODE = "buff_mic"
DESCRIPTION = "Buff clean mic"
CONF = eq.CONF.with_name("buff-mic.conf")
MARK = "# buff-mic layout 1"
THRESHOLD = 50.0  # percent sure it's a voice before letting sound through


def available() -> bool:
    return eq.plugin(eq.NOISE) is not None


def config(mic: str) -> str:
    return f"""# Written by Buff: the headset mic's noise filter. Changes are lost; use Buff's app.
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
                    {{ type = ladspa name = rnnoise plugin = "{eq.plugin(eq.NOISE) or eq.NOISE}"
                      label = noise_suppressor_mono
                      control = {{ "VAD Threshold (%)" = {THRESHOLD} "VAD Grace Period (ms)" = 200 }} }}
                ]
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
                node.name   = "{NODE}"
                media.class = Audio/Source
                audio.channels = 1
                audio.position = [ MONO ]
            }}
        }}
    }}
]
"""


def running() -> bool:
    return (eq._run("systemctl", "--user", "is-active", UNIT) or "").strip() == "active"


def current() -> bool:
    try:
        return MARK in CONF.read_text()
    except OSError:
        return False


def start(mic: str) -> bool:
    stop()
    CONF.write_text(config(mic))
    return eq._run("systemd-run", "--user", f"--unit={UNIT}", "--collect", "--quiet",
                   "--description=Buff: headset mic noise filter",
                   "pipewire", "-c", str(CONF)) is not None


def stop() -> None:
    eq._run("systemctl", "--user", "stop", UNIT)
