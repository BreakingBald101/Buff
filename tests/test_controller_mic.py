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
