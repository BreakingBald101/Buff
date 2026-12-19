import subprocess
import types
import wave

from buff import audio, driver, micfilter, report, tuning
from test_driver import _session_with


def test_builtin_library(tmp_path, monkeypatch):
    monkeypatch.setattr(micfilter, "sounds_dir", lambda: tmp_path)
    clips = micfilter.sounds()
    assert len(clips) >= 12
    for name in clips:
        with wave.open(str(micfilter.sound_path(name))) as wav:
            assert wav.getnchannels() == 1 and wav.getsampwidth() == 2
            assert 0.1 < wav.getnframes() / wav.getframerate() < 3
            assert any(wav.readframes(wav.getnframes()))
    (tmp_path / "bad.wav").symlink_to(tmp_path / "notes.txt")
    (tmp_path / "notes.txt").write_text("private")
    assert micfilter.sound_path("bad.wav") is None
    assert micfilter.sound_path("notes.txt") is None


def test_local_preview_and_chat_mix(monkeypatch):
    played = []
    def launch(args, **kwargs):
        played.append(args[1])
        return types.SimpleNamespace(wait=lambda: 0)
    monkeypatch.setattr(subprocess, "Popen", launch)
    clip = "Buff - Ready.wav"
    assert micfilter.play(clip, "speaker", to_mic=False)
    assert played == ["--target=speaker"]
    played.clear()
    monkeypatch.setattr(audio, "_monitor_stream", lambda *args: None)
    assert micfilter.play(clip, "speaker")
    assert played == ["--target=buff_mic_mix", "--target=speaker"]
    played.clear()
    monkeypatch.setattr(audio, "_monitor_stream", lambda *args: "7")
    assert micfilter.play(clip, "speaker")
    assert played == ["--target=buff_mic_mix"]
    assert not micfilter.play(clip, micfilter.MIX, to_mic=False)


def test_tap_and_hold_play_once(tmp_path, monkeypatch):
    path = tmp_path / "profile.toml"
    key = "PADDLE_L1"
    tuning.save(tuning.Config(buttons={key: "sound:Buff - Victory.wav"},
                              hold={key: "sound:Buff - Laser.wav"}), path)
    cfg = tuning.load(path)
    assert not cfg.problems and tuning.uses_sounds(cfg)
    s = _session_with(cfg)
    played = []
    monkeypatch.setattr(driver, "play_sound", played.append)
    shown = []
    s.pad = types.SimpleNamespace(show=lambda *a: shown.append(set(a[-1])), neutral=lambda: None)
    s.kbd = None
    for t, down in [(0, True), (.1, False), (.12, False), (.4, False),
                    (1, True), (1.5, True), (2, True), (2.1, False)]:
        s.state = report.State(pressed={key} if down else set())
        s.render(t)
    assert played == ["Buff - Victory.wav", "Buff - Laser.wav"]
    assert not any(shown)
