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

import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from buff import headset, tuning

SINK_PREFIX = "alsa_output.usb-Scuf_Gaming_"
SOURCE_PREFIX = "alsa_input.usb-Scuf_Gaming_"
SIDETONE = "Headset Playback Volume"
SIDETONE_SWITCH = "Headset Playback Switch"


def plain_env() -> dict[str, str]:
    """The environment for commands whose answers Buff reads: untranslated, so "Mute: yes"
    is never "Mute: ja" or "Mute: oui" (which read as unmuted, and the mic could never be
    switched back on from the controller)."""
    env = {k: v for k, v in os.environ.items() if k not in ("LANGUAGE", "LC_MESSAGES")}
    env["LC_ALL"] = "C.UTF-8"  # untranslated, but device names keep their accents
    return env


def _run(*args: str, timeout: float = 5) -> str | None:
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                           env=plain_env(), errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def background(fn, *args) -> None:
    """Run an audio command without holding up the controller."""
    threading.Thread(target=fn, args=args, daemon=True).start()


class SerialJobs:
    """One worker per independent stream. Mic releases never wait for EQ setup."""

    def __init__(self, name: str):
        self.name = name
        self.jobs = queue.Queue()
        self.lock = threading.Lock()
        self.started = False

    def _worker(self):
        while True:
            fn, done = self.jobs.get()
            try:
                fn()
            except Exception:
                import logging
                logging.getLogger("buff").exception("audio job failed")
            finally:
                done.set()

    def __call__(self, fn, wait: float = 0.0) -> None:
        with self.lock:
            if not self.started:
                threading.Thread(target=self._worker, daemon=True, name=self.name).start()
                self.started = True
        done = threading.Event()
        self.jobs.put((fn, done))
        if wait:
            done.wait(wait)


serial = SerialJobs("buff-audio")
mic_jobs = SerialJobs("buff-mic")
volume_jobs = SerialJobs("buff-volume")


# The commands Buff's sound features run, and what each one is needed for.
TOOLS = {
    "pactl": "headset volume, mic, sidetone and switching to the headset",
    "amixer": "the controller's own sidetone",
    "pw-dump": "the equalizer, surround and night mode",
    "pw-cli": "changing the equalizer live",
    "parec": "the mic check's level meter",
}
# Which package has each command, by package manager
TOOL_PACKAGES = {
    "dnf": {"pactl": "pulseaudio-utils", "amixer": "alsa-utils", "pw-dump": "pipewire-utils",
            "pw-cli": "pipewire-utils", "parec": "pulseaudio-utils"},
    "pacman": {"pactl": "libpulse", "amixer": "alsa-utils", "pw-dump": "pipewire",
               "pw-cli": "pipewire", "parec": "libpulse"},
    "apt": {"pactl": "pulseaudio-utils", "amixer": "alsa-utils", "pw-dump": "pipewire-bin",
            "pw-cli": "pipewire-bin", "parec": "pulseaudio-utils"},
}


def missing_tools(which=shutil.which) -> dict[str, str]:
    """The sound commands that aren't installed: name -> what stops working without it."""
    return {name: why for name, why in TOOLS.items() if which(name) is None}


def _names(kind: str) -> list[str]:
    out = _run("pactl", "list", "short", kind) or ""
    return [line.split("\t")[1] for line in out.splitlines() if "\t" in line]


def wakes_follow(line: str) -> bool:
    """Whether a `pactl subscribe` line means Buff's sound chain may need to move: an
    new playback stream, output hotplug or default change. Ignore volume and move events."""
    return bool(re.match(r"Event '(new|remove)' on sink #", line)
                or re.match(r"Event 'new' on sink-input #", line)
                or re.match(r"Event 'change' on server", line))


def wakes_repair(line: str) -> bool:
    """Whether a `pactl subscribe` line may mean the headset or its mic was lost."""
    return bool(re.match(r"Event '(new|remove)' on (sink|source) #", line)
                or re.match(r"Event '(new|change)' on card #", line))


class SoundWatch:
    """Told by the sound system the moment an output comes or goes or the default
    changes (`pactl subscribe`), instead of asking every couple of seconds."""

    def __init__(self) -> None:
        self.changed = threading.Event()
        self.devices = threading.Event()  # an output, mic or sound card came, went or changed
        self.alive = False

    def start(self) -> bool:
        if not shutil.which("pactl"):
            return False
        threading.Thread(target=self._listen, daemon=True, name="buff-sound-watch").start()
        return True

    def _listen(self) -> None:
        import time
        while True:
            try:
                proc = subprocess.Popen(["pactl", "subscribe"], stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, text=True, env=plain_env())
            except OSError:
                self.alive = False
                return
            self.alive = True
            self.changed.set()  # (anything could have changed while it wasn't listening)
            for line in proc.stdout:
                if wakes_follow(line):
                    self.changed.set()
                if wakes_repair(line):
                    self.devices.set()
            proc.wait()
            self.alive = False  # the sound system restarted: listen again shortly
            time.sleep(3)


def outputs() -> list[str]:
    """Every output (speakers, headphones…), Buff's own left out."""
    return [n for n in _names("sinks") if not n.startswith("buff_")]


lead_node: str | None = None  # the controller whose headset counts (the driver sets it)


def _pick(kind: str, names: list[str], node: str | None) -> str | None:
    """With several controllers' headsets, the one on this controller (a hidraw node);
    none given: on the lowest-numbered player's."""
    if len(names) < 2:
        return names[0] if names else None
    from buff import device, status
    cards = {d.get("name"): (d.get("properties") or {}).get("alsa.card") for d in _list(kind)}
    node = node or lead_node
    players = sorted(status.read().get("controllers") or [], key=lambda c: c.get("player") or 9)
    for n in [node] if node else [c["node"] for c in players if c.get("node")]:
        usb = device._usb_parent(n) + "/"
        for name in names:
            card = cards.get(name)
            if card is not None and os.path.realpath(
                    f"/sys/class/sound/card{card}/device").startswith(usb):
                return name
    return names[0]


def sink(node: str | None = None) -> str | None:
    """The controller's headphones, as PipeWire names them."""
    return _pick("sinks", [n for n in _names("sinks") if n.startswith(SINK_PREFIX)], node)


def source(node: str | None = None) -> str | None:
    """The controller's mic (never a sink's monitor)."""
    return _pick("sources", [n for n in _names("sources") if n.startswith(SOURCE_PREFIX)
                             and not n.endswith(".monitor")], node)


def defaults() -> tuple[str | None, str | None]:
    s = _run("pactl", "get-default-sink")
    m = _run("pactl", "get-default-source")
    return (s.strip() if s else None), (m.strip() if m else None)


# The speakers and mic in use when the controller's headset isn't: what Buff puts back.
REMEMBERED = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "buff" / "sound-before.json"


def is_ours(name: str | None) -> bool:
    """The controller's own sound devices, or one of Buff's (equaliser, mic chain)."""
    return bool(name) and (name.startswith(SINK_PREFIX) or name.startswith(SOURCE_PREFIX)
                           or name.startswith("buff_"))


def remember(defaults_now: tuple[str | None, str | None]) -> None:
    """Note whichever of the current defaults aren't the controller's, to put back later."""
    out, mic = defaults_now
    keep = {k: v for k, v in (("sink", out), ("source", mic)) if v and not is_ours(v)}
    if "sink" in keep and muted("sink", keep["sink"]):
        del keep["sink"]  # muted speakers aren't what anyone listens to
    if not keep:
        return
    from buff.files import read_json
    old = read_json(REMEMBERED)
    if all(old.get(k) == v for k, v in keep.items()):
        return
    old.update(keep)
    try:
        REMEMBERED.parent.mkdir(parents=True, exist_ok=True)
        REMEMBERED.write_text(json.dumps(old))
    except OSError:
        pass


def parse_list(text: str) -> list[dict]:
    """`pactl list sinks` (or sources, sink-inputs, source-outputs) as plain text, in the
    shape `pactl -f json` gives: [{"index", "name", "sink"/"source", "properties"}].
    PulseAudio's tools before version 16 (Ubuntu 22.04) have no JSON."""
    items: list[dict] = []
    for line in text.splitlines():
        head = re.match(r"^(Sink|Source|Sink Input|Source Output) #(\d+)", line)
        if head:
            items.append({"index": int(head.group(2)), "properties": {}})
            continue
        if not items:
            continue
        prop = re.match(r'^\t\t([\w.\-]+) = "(.*)"$', line)
        if prop:
            items[-1]["properties"][prop.group(1)] = prop.group(2)
            continue
        if line.startswith("\tMute: "):
            items[-1]["mute"] = line.split(": ", 1)[1].strip() == "yes"
            continue
        if line.startswith("\tVolume: "):
            items[-1]["volume"] = line.split(": ", 1)[1]
            continue
        field = re.match(r"^\t(Name|Sink|Source): (.*)$", line)
        if field:
            key, value = field.group(1).lower(), field.group(2).strip()
            items[-1][key] = int(value) if key != "name" and value.isdigit() else value
    return items


def _list(kind: str) -> list[dict]:
    """Sound devices or streams with their properties: JSON where pactl has it, else its
    plain text."""
    out = _run("pactl", "-f", "json", "list", kind)
    if out is not None:
        try:
            data = json.loads(out)
            return data if isinstance(data, list) else []
        except ValueError:
            pass
    return parse_list(_run("pactl", "list", kind) or "")


def _best(kind: str) -> str | None:
    """The device the sound system ranks highest, leaving out the controller and Buff's."""
    devices = _list(kind)
    best, best_p = None, -1
    for d in devices:
        name, props = d.get("name", ""), d.get("properties", {})
        if is_ours(name) or name.endswith(".monitor"):
            continue
        try:
            p = int(props.get("priority.session", 0))
        except (TypeError, ValueError):
            p = 0
        if p > best_p:
            best, best_p = name, p
    return best


WIREPLUMBER_DEFAULTS = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "wireplumber" / "default-nodes"


def _chosen_before(key: str) -> list[str]:
    """The sound system's own history of chosen speakers or mics, newest first."""
    try:
        text = WIREPLUMBER_DEFAULTS.read_text()
    except OSError:
        return []
    found = {}
    for line in text.splitlines():
        k, _, v = line.partition("=")
        base = "default.configured.audio." + key
        if k == base:
            found[-1] = v.strip()
        elif k.startswith(base + ".") and k[len(base) + 1:].isdigit():
            found[int(k[len(base) + 1:])] = v.strip()
    return [found[i] for i in sorted(found)]


def to_restore(before: tuple[str | None, str | None]) -> tuple[str | None, str | None]:
    """What to put back: what was default before, unless that was the controller (as it
    can be after a restart); then the speakers and mic Buff remembers, then the newest
    the sound system's own history has, then the one it ranks highest."""
    from buff.files import read_json
    saved = read_json(REMEMBERED)
    picked = []
    for value, key, kind in ((before[0], "sink", "sinks"), (before[1], "source", "sources")):
        present = _names(kind)
        if value and value in present and not is_ours(value) and not (kind == "sinks" and muted("sink", value)):
            picked.append(value)
            continue
        old = saved.get(key)
        if old and old in present and not (kind == "sinks" and muted("sink", old)):
            picked.append(old)
            continue
        history = [n for n in _chosen_before(key) if not is_ours(n) and n in present
                   and not (kind == "sinks" and muted("sink", n))]  # muted speakers: silence
        picked.append(history[0] if history else _best(kind))
    return picked[0], picked[1]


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


MIC_BOOST_MAX = 300


def set_volume(kind: str, name: str | None, percent: int) -> None:
    top = MIC_BOOST_MAX if kind == "source" else tuning.PLAYBACK_MAX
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


def output_in_use() -> str | None:
    """What the person is listening on: the default output, or, while Buff's sound chain
    is it, wherever that sends the sound (the controller's headset, if nothing says)."""
    default = defaults()[0]
    if default and default.startswith("buff_"):
        from buff import eq
        return eq.target() or sink()
    return default or sink()


# ---- the game's and the voice chat's own volumes ---------------------------------------
# Voice chat apps, by the start of the name or program they play sound under. Discord's
# calls are "WEBRTC VoiceEngine".
CHAT_APPS = re.compile(
    r"(discord(canary|ptb)?|webrtc voiceengine|vesktop|equibop|webcord|legcord|armcord|teamspeak\d?"
    r"|ts3client\w*|mumble|steam|steamwebhelper|zoom|skype(forlinux)?|slack|teams-for-linux"
    r"|telegram-desktop|signal-desktop|element-desktop)(?![a-z0-9])", re.I)
# Neither a game nor (as far as Buff can tell) a chat: browsers, players, the desktop.
OTHER_APPS = re.compile(
    r"(firefox|librewolf|zen|chrome|chromium|google-chrome|google chrome|brave|vivaldi|opera|msedge"
    r"|microsoft-edge|microsoft edge|spotify|vlc|mpv|haruna|elisa|strawberry|rhythmbox|audacious|totem"
    r"|obs|plasmashell|kwin\w*|gnome-shell|speech-dispatcher\w*|libcanberra|canberra-gtk-play|paplay|pacat"
    r"|pw-play|pw-cat|pipewire|easyeffects|systemsettings|xdg-desktop-portal\w*)(?![a-z0-9])", re.I)


def app_kind(stream: dict) -> str | None:
    """"chat", "game", or None for a playback stream that's neither."""
    props = stream.get("properties") or {}
    name, program = (str(props.get(k) or "") for k in ("application.name", "application.process.binary"))
    if not (name or program) or any(str(props.get(k) or "").startswith(("buff", "output.buff", "output.loopback"))
                                    for k in ("node.name", "media.name")):
        return None  # Buff's own sound chain and voice playback
    role = str(props.get("media.role") or "").lower()
    if CHAT_APPS.match(name) or CHAT_APPS.match(program) or role in ("phone", "communication"):
        return "chat"
    # (by the program where it's known: some games are built on Chromium and say so)
    if OTHER_APPS.match(program or name) or role in ("event", "notification", "music", "video", "movie", "a11y"):
        return None
    return "game"


def stream_volume(stream: dict) -> int | None:
    """Percent, the louder side, from pactl's JSON or its plain text."""
    v = stream.get("volume")
    text = " ".join(f"/ {c.get('value_percent')}" for c in v.values() if isinstance(c, dict)) \
        if isinstance(v, dict) else str(v or "")
    found = [int(n) for n in re.findall(r"/\s*(\d+)%", text)]
    return max(found) if found else None


def app_streams() -> dict[str, list[tuple[int, int, bool]]]:
    """What games and voice chats are playing now: (stream, volume %, muted) for each."""
    out: dict[str, list[tuple[int, int, bool]]] = {"game": [], "chat": []}
    for s in _list("sink-inputs"):
        kind, percent = app_kind(s), stream_volume(s)
        if kind and percent is not None and "index" in s:
            out[kind].append((s["index"], percent, bool(s.get("mute"))))
    return out


def app_volumes() -> dict[str, tuple[int, bool] | None]:
    """The game's and the chat's volume and whether it's muted (the loudest of several)."""
    return {kind: (max(p for _i, p, _m in found), all(m for _i, _p, m in found)) if found else None
            for kind, found in app_streams().items()}


def nudge_app_volume(kind: str, step: int) -> None:
    """The "game" or "chat" volume up or down by `step` percent, and unmute it. Up to 100%:
    turn the other one down for more. The sound system remembers it for each app."""
    for index, percent, mute in app_streams()[kind]:
        _run("pactl", "set-sink-input-volume", str(index),
             f"{max(0, min(max(100, percent), percent + step))}%")
        if mute:
            _run("pactl", "set-sink-input-mute", str(index), "0")


def nudge_volume(step: int) -> int | None:
    """The volume of what's being listened on, up or down by `step` percent (and unmute
    it). Returns the new %."""
    out = output_in_use()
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


def move_streams(from_sink: str | None, to_sink: str | None, kind: str = "sink") -> int:
    """Move what's playing on one sound device to another (kind "sink"), or what's
    recording from one mic to another (kind "source"); never Buff's own streams.
    Returns how many moved."""
    if not (from_sink and to_sink):
        return 0
    stream = "sink-input" if kind == "sink" else "source-output"
    devices = _list(f"{kind}s")
    streams = _list(f"{stream}s")
    index = next((d.get("index") for d in devices if d.get("name") == from_sink), None)
    if index is None:
        return 0
    moved = 0
    for i in streams:
        props = i.get("properties") or {}
        if i.get(kind) != index or props.get("media.name") in OWN_STREAMS \
                or str(props.get("node.name", "")).startswith("buff_"):
            continue
        if _run("pactl", f"move-{stream}", str(i["index"]), to_sink) is not None:
            moved += 1
    return moved


def switch_mic(old: str | None, new: str | None, sleep=time.sleep) -> None:
    """Put everything that records one mic onto another, the computer's default included.
    The sound system moves apps itself when the default changes, and the two can cross and
    leave an app (a voice chat) on the old mic, so look again until none is left there."""
    if not (old and new):
        return
    if defaults()[1] == old:
        set_defaults(None, new)
    clear = 0
    for _ in range(8):
        clear = 0 if move_streams(old, new, "source") else clear + 1
        if clear == 2:
            return
        sleep(0.25)


# ---- sidetone through Buff ----------------------------------------------------------
# For mics too quiet for the controller's own sidetone: PipeWire loops the mic (after
# any boost) back into the headset. Clearer, with a short playback buffer.

SOFT = "buff-sidetone"
METER = "buff-mic-meter"
OWN_STREAMS = {SOFT, METER, "Buff headset EQ", "Buff headset sound", "Buff sound",
               "Buff Mic"}  # never moved


def soft_sidetone_ids(text: str | None = None) -> list[str]:
    if text is None:
        text = _run("pactl", "list", "modules", "short") or ""
    return [line.split("\t")[0] for line in text.splitlines()
            if "module-loopback" in line and SOFT in line]


def stop_soft_sidetone() -> None:
    for module in soft_sidetone_ids():
        _run("pactl", "unload-module", module)


def _soft_input() -> str | None:
    """The loop's playback stream, to set its volume."""
    text = _run("pactl", "list", "sink-inputs") or ""
    current = None
    for line in text.splitlines():
        m = re.match(r"Sink Input #(\d+)", line)
        if m:
            current = m.group(1)
        elif f'media.name = "{SOFT}"' in line:
            return current
    return None


def _monitor_stream(mic: str, out: str) -> str | None:
    """Reuse only our own loop with both endpoints still connected."""
    stream = None
    for kind, name, streams in (("sink", out, "sink-inputs"), ("source", mic, "source-outputs")):
        matches = [x for x in _list(streams) if (x.get("properties") or {}).get("media.name") == SOFT]
        if len(matches) != 1 or matches[0].get("corked") or matches[0].get("mute"):
            return None
        index = matches[0].get(kind)
        if index is None or not any(d.get("name") == name and d.get("index") == index
                                    for d in _list(kind + "s")):
            return None
        if kind == "sink":
            stream = str(matches[0]["index"])
    return stream


def start_soft_sidetone(percent: int, mic: str | None = None) -> bool:
    """Play the mic (or `mic`, such as Buff's filtered one) in the headset at `percent`
    volume. Preserve the loop when only the voice effect or level changes."""
    mic, out = mic or source(), sink()
    level = f"{max(1, min(100, percent))}%"
    stream = _monitor_stream(mic, out) if mic and out else None
    if stream and _run("pactl", "set-sink-input-volume", stream, level) is not None:
        return True
    stop_soft_sidetone()
    if not (mic and out):
        return False
    if _run("pactl", "load-module", "module-loopback", f"source={mic}", f"sink={out}",
            "latency_msec=10", "source_dont_move=true", "sink_dont_move=true",
            f"sink_input_properties=media.name={SOFT}",
            f"source_output_properties=media.name={SOFT}") is None:
        return False
    stream = _soft_input()
    if stream:
        _run("pactl", "set-sink-input-volume", stream, level)
    return True


def apply_sidetone(percent: int, via: str, mic: str | None = None) -> None:
    """The [audio] sidetone setting: -1 leaves everything alone; 0 switches both kinds
    off; above 0 switches on the chosen kind ("controller", "buff" or "raw") and the other off."""
    if percent < 0:
        return
    if percent > 0 and via in ("buff", "raw"):
        set_sidetone(0)
        start_soft_sidetone(percent, None if via == "raw" else mic)
    else:
        stop_soft_sidetone()
        set_sidetone(percent)


# ---- mic level, for the app's meter --------------------------------------------------

def level_meter(name: str | None) -> subprocess.Popen | None:
    """A raw 8 kHz mono recording of the mic, read by the app to show a level meter. It ends
    with its mic: sent on to another, it could hold a Bluetooth headset in call mode."""
    if not name:
        return None
    try:
        return subprocess.Popen(["parec", f"--device={name}", "--raw", "--format=s16le",
                                 "--rate=8000", "--channels=1", "--latency-msec=50",
                                 f"--property=media.name={METER}",
                                 "--property=node.dont-reconnect=true",
                                 "--property=node.dont-fallback=true"],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return None


def suggest_mic(quiet: list[float], talking: list[float], level: int) -> tuple[int, bool]:
    """From a mic check (peaks while quiet, then while talking, at the current level in %):
    the level that puts speech at a healthy loudness, and whether the background is noisy
    enough to want the noise filter."""
    def high(xs: list[float]) -> float:
        xs = sorted(xs)
        return xs[int(len(xs) * 0.9)] if xs else 0.0
    speech, noise = high(talking), high(quiet)
    if speech < 0.01:
        return level, noise > 0.05  # nothing heard: leave it alone
    new = round(level * 0.5 / speech / 5) * 5  # speech peaking around half way
    new = max(25, min(MIC_BOOST_MAX, new))
    return new, noise * new / max(1, level) > 0.06


# ---- is the headset in use? (keeps a wireless controller awake: see awake.py) -----------

WATCH = "buff-sound-watch"
OWN_STREAMS.add(WATCH)


def _own(stream: dict) -> bool:
    """Buff's own sound chain, sidetone and voice playback."""
    props = stream.get("properties") or {}
    return props.get("media.name") in OWN_STREAMS or any(
        str(props.get(k) or "").startswith(("buff", "output.buff", "output.loopback"))
        for k in ("node.name", "media.name"))


def headset_use(headset: str) -> tuple[bool, bool]:
    """Apps playing to the headset (or into Buff's equalizer in front of it), not paused:
    (a voice chat among them, anything else among them)."""
    from buff import eq
    names = {d.get("index"): d.get("name", "") for d in _list("sinks")}
    chat = other = False
    for s in _list("sink-inputs"):
        if s.get("corked") or _own(s) or names.get(s.get("sink")) not in (headset, eq.NODE):
            continue
        props = s.get("properties") or {}
        name, program = (str(props.get(k) or "") for k in ("application.name", "application.process.binary"))
        role = str(props.get("media.role") or "").lower()
        if CHAT_APPS.match(name) or CHAT_APPS.match(program) or role in ("phone", "communication"):
            chat = True
        else:
            other = True
    return chat, other


def sound_recorder(headset: str) -> subprocess.Popen | None:
    """What the headset is playing, as raw 8 kHz mono, to tell real sound from silence.
    Only while an app plays to it: a recording keeps the headset's sound running."""
    try:
        return subprocess.Popen(["parec", f"--device={headset}.monitor", "--raw", "--format=s16le",
                                 "--rate=8000", "--channels=1", "--latency-msec=100",
                                 f"--property=media.name={WATCH}",
                                 "--property=node.dont-reconnect=true",
                                 "--property=node.dont-fallback=true"],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=plain_env())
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
