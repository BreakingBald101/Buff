"""Buff works on the controller's mic only, and leaves every other one alone."""

from buff import audio, micfilter

SCUF = audio.SOURCE_PREFIX + "pad-00.mono"
BLUETOOTH, CAM = "bluez_input.02:00:00:00:00:01", "alsa_input.usb-cam"


def test_only_the_controllers_mic_is_used(monkeypatch):
    here = [BLUETOOTH, CAM, SCUF, micfilter.NODE, SCUF + ".monitor"]
    monkeypatch.setattr(audio, "_names", lambda _kind: list(here))
    assert audio.source() == SCUF
    here.remove(SCUF)
    assert audio.source() is None  # (never another mic in its place)


def test_the_meter_ends_with_its_mic_and_is_never_moved(monkeypatch):
    """Moved onto Buff Mic, the app's meter fell onto a Bluetooth mic when the controller
    went off, and held that headset in call mode."""
    ran = []
    monkeypatch.setattr(audio.subprocess, "Popen", lambda args, **_k: ran.append(args))
    audio.level_meter(SCUF)
    assert f"--property=media.name={audio.METER}" in ran[0]
    assert "--property=node.dont-reconnect=true" in ran[0]
    assert "--property=node.dont-fallback=true" in ran[0]
    monkeypatch.setattr(audio, "_list", lambda kind: [
        {"index": 7, "source": 0, "properties": {"media.name": audio.METER}}]
        if kind == "source-outputs" else [{"name": SCUF, "index": 0}])
    moves = []
    monkeypatch.setattr(audio, "_run", lambda *a: moves.append(a))
    assert audio.move_streams(SCUF, micfilter.NODE, "source") == 0 and moves == []


def test_an_older_buffs_visible_mixer_is_replaced(monkeypatch):
    """Shown as an output called "Buff", the mixer could be picked, and swallowed all sound."""
    modules, ran = ["1\tmodule-null-sink\tsink_name=buff_mic_mix channel_map=mono",
                    "2\tmodule-remap-source\tmaster=buff_mic_mix.monitor source_name=buff_mic channel_map=mono"], []

    def run(*a, **_k):
        ran.append(a)
        if a[:3] == ("pactl", "list", "modules"):
            return "\n".join(modules)
        if a[:2] == ("pactl", "unload-module"):
            modules[:] = [m for m in modules if not m.startswith(a[2] + "\t")]
        if a[:2] == ("pactl", "load-module"):
            modules.append(f"{len(ran) + 9}\t{a[2]}\t{' '.join(a[3:])}")
        return ""
    monkeypatch.setattr(micfilter.eq, "_run", run)
    monkeypatch.setattr(audio, "_names", lambda _kind: [micfilter.NODE])
    assert not micfilter.mixer_ready()
    assert micfilter.start(SCUF) and micfilter.mixer_ready()
    assert len(modules) == 2 and micfilter.HIDDEN in modules[0]
    loads = [a for a in ran if a[1] == "load-module"]
    assert micfilter.start(SCUF, voice="deep")  # a new voice: the same mixer, chats stay on
    assert [a for a in ran if a[1] == "load-module"] == loads
