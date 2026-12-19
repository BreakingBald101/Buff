"""On-demand local audio diagnostics and session-only stream controls."""
import os
import wave
from datetime import datetime

from buff import audio, micfilter


def streams():
    found = {}
    for item in audio._list("sink-inputs"):
        p = item.get("properties", {})
        name = p.get("application.name") or p.get("application.process.binary")
        serial = p.get("object.serial")
        if not name or serial is None or any(str(p.get(k, "")).lower().startswith("buff")
                for k in ("node.name", "application.name", "media.name")):
            continue
        try:
            levels = tuple(int(v["value"]) for v in item["volume"].values())
            if levels and min(levels) >= 0:
                found[(int(item["index"]), str(serial), name)] = levels
        except (AttributeError, KeyError, ValueError, TypeError):
            continue
    return found


def report():
    lines = []
    for kind, label, name in zip(("sinks", "sources"), ("Output", "Microphone"), audio.defaults()):
        dev = next((d for d in audio._list(kind) if d.get("name") == name), None)
        if not name or not dev:
            lines.append(f"{label} unavailable. Check system sound settings.")
            continue
        level = audio.volume(kind[:-1], name)
        state = "muted" if dev.get("mute") else (f"{level}%" if level is not None else "level unknown")
        lines.append(f"{label} · {dev.get('description') or 'system default'} · {state}")
    lines.append("Buff mic effects " + ("running" if micfilter.running() else "off"))
    return "\n".join(lines), streams()


def balance(baseline, game, chat, amount):
    current = streams()
    if game == chat or not -1 <= amount <= 1:
        return False
    for key in (game, chat):
        if key not in current or key not in baseline or len(current[key]) != len(baseline[key]):
            return False
    for key, scale in ((game, 1 - max(amount, 0)), (chat, 1 + min(amount, 0))):
        values = [str(round(v * scale)) for v in baseline[key]]
        if audio._run("pactl", "set-sink-input-volume", str(key[0]), *values) is None:
            if key == chat:
                audio._run("pactl", "set-sink-input-volume", str(game[0]), *map(str, current[game]))
            return False
    return True


RATE = 24000
LIMIT = RATE * 2 * 10


def save_recording(data):
    if not data or len(data) > LIMIT or len(data) % 2:
        raise ValueError("Invalid sample count")
    folder = micfilter.sounds_dir()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / (datetime.now().strftime("Recording %Y-%m-%d %H-%M-%S-%f") + ".wav")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as out, wave.open(out, "wb") as clip:
            clip.setparams((1, 2, RATE, 0, "NONE", ""))
            clip.writeframes(data)
    except OSError:
        path.unlink(missing_ok=True)
        raise
    return path.name


def inputs():
    """Only existing mic clients. Never offer monitor/screen capture or internal links."""
    sources = {d["index"]: d for d in audio._list("sources") if "index" in d
               and d.get("name") and not d["name"].endswith(".monitor")}
    found = {}
    for item in audio._list("source-outputs"):
        p = item.get("properties") or {}
        name = p.get("application.name") or p.get("application.process.binary")
        serial = p.get("object.serial")
        source = sources.get(item.get("source"))
        if not source or not name or serial is None or not isinstance(item.get("index"), int):
            continue
        if p.get("media.name") in audio.OWN_STREAMS or any(
                str(p.get(k, "")).lower().startswith("buff") for k in ("node.name", "application.name")):
            continue
        label = (micfilter.DESCRIPTION if source["name"] == micfilter.NODE
                 else source.get("description") or "Other mic")
        if item.get("mute") or source.get("mute"):
            label += " (muted)"
        if item.get("corked"):
            label += " (paused)"
        found[item["index"], str(serial), name] = label
    return found, any(d["name"] == micfilter.NODE for d in sources.values())


def route_input(key):
    clients, available = inputs()
    if not available or key not in clients:
        return False
    return audio._run("pactl", "move-source-output", str(key[0]), micfilter.NODE) is not None
