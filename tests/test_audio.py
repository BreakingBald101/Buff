import pytest

from buff import audio


def test_volume_text_is_read():
    text = "Volume: front-left: 26214 /  40% / -23.88 dB,   front-right: 26214 /  40% / -23.88 dB"
    assert audio.parse_volume(text) == 40
    assert audio.parse_volume("nonsense") is None


def test_peak_of_quiet_and_loud_audio():
    assert audio.peak(b"") == 0.0
    assert audio.peak((0).to_bytes(2, "little", signed=True) * 10) == 0.0
    loud = (-32768).to_bytes(2, "little", signed=True) + (100).to_bytes(2, "little", signed=True)
    assert audio.peak(loud) == 1.0


def test_missing_headset_is_quiet(monkeypatch):
    monkeypatch.setattr(audio, "_run", lambda *a, **k: None)
    assert audio.sink() is None and audio.source() is None
    assert audio.toggle_mic() is None and audio.nudge_volume(5) is None
    assert audio.muted("source", None) is None


def test_mic_and_playback_boost_limits(monkeypatch):
    sent = []
    monkeypatch.setattr(audio, "_run", lambda *a, **k: sent.append(a) or "")
    audio.set_volume("source", "mic", 250)
    audio.set_volume("source", "mic", 900)
    audio.set_volume("sink", "out", 150)
    audio.set_volume("sink", "out", 200)
    assert [a[-1] for a in sent] == ["250%", "300%", "150%", "150%"]


def test_finds_only_buffs_own_loop():
    text = ("12\tmodule-loopback\tsource=a sink=b sink_input_properties=media.name=buff-sidetone\n"
            "13\tmodule-loopback\tsource=c sink=d\n14\tmodule-null-sink\tbuff-sidetone\n")
    assert audio.soft_sidetone_ids(text) == ["12"]


def test_sidetone_setting_picks_one_kind(monkeypatch):
    calls = []
    monkeypatch.setattr(audio, "set_sidetone", lambda p: calls.append(("controller", p)))
    monkeypatch.setattr(audio, "start_soft_sidetone", lambda p, mic=None: calls.append(("buff", p)))
    monkeypatch.setattr(audio, "stop_soft_sidetone", lambda: calls.append(("buff", 0)))
    audio.apply_sidetone(-1, "buff")
    assert calls == []
    audio.apply_sidetone(40, "buff")
    assert calls == [("controller", 0), ("buff", 40)]
    calls.clear()
    audio.apply_sidetone(40, "controller")
    assert calls == [("buff", 0), ("controller", 40)]


def test_mic_chain_layouts():
    from buff import micfilter
    plain = micfilter.config("mic", noise=False, voice="off")
    assert "label = copy" in plain  # nothing chosen: passes sound through
    radio = micfilter.config("mic", noise=True, voice="radio")
    if micfilter.available() and micfilter.voices_available():
        assert 'output = "rnnoise:Output" input = "fx0:In"' in radio
        assert 'outputs = [ "fx2:Output" ]' in radio
    custom = micfilter.config("mic", noise=False, voice="custom", pitch=0.7)
    if micfilter.voices_available():
        assert '"Pitch co-efficient" = 0.7' in custom
    assert micfilter.layout(True, "radio", 1.0) in radio.splitlines()


def test_mic_check_suggestion():
    # quiet room, speech peaking at 0.1 at 100%: raise to put it about half way
    level, noisy = audio.suggest_mic([0.002] * 50, [0.1] * 100, 100)
    assert level == 300 and not noisy  # capped at the boost limit
    level, noisy = audio.suggest_mic([0.08] * 50, [0.5] * 100, 160)
    assert level == 160 and noisy
    assert audio.suggest_mic([0.0] * 10, [0.0] * 10, 120) == (120, False)


def test_never_puts_the_controller_back_as_the_speakers(monkeypatch, tmp_path):
    from buff import audio
    monkeypatch.setattr(audio, "REMEMBERED", tmp_path / "sound-before.json")
    monkeypatch.setattr(audio, "WIREPLUMBER_DEFAULTS", tmp_path / "default-nodes")
    scuf = audio.SINK_PREFIX + "x.analog-stereo"
    scuf_mic = audio.SOURCE_PREFIX + "x.mono-fallback"
    sinks = [scuf, "speakers", "hdmi", "buff_eq"]
    monkeypatch.setattr(audio, "_names", lambda kind: sinks if kind == "sinks" else [scuf_mic, "desk_mic", "buff_mic"])
    monkeypatch.setattr(audio, "_best", lambda kind: "hdmi" if kind == "sinks" else "desk_mic")
    assert audio.is_ours(scuf) and audio.is_ours("buff_eq") and not audio.is_ours("speakers")
    # what was default before was real speakers: those
    assert audio.to_restore(("speakers", "desk_mic")) == ("speakers", "desk_mic")
    # it was the controller itself (after a restart), nothing remembered: the best there is
    assert audio.to_restore((scuf, scuf_mic)) == ("hdmi", "desk_mic")
    # remembered speakers win over the best guess; the controller is never remembered
    audio.remember((scuf, scuf_mic))
    assert not (tmp_path / "sound-before.json").exists()
    audio.remember(("speakers", scuf_mic))
    assert audio.to_restore((scuf, scuf_mic)) == ("speakers", "desk_mic")
    sinks.remove("speakers")  # remembered speakers gone (unplugged): fall back
    assert audio.to_restore(("speakers", "gone_mic")) == ("hdmi", "desk_mic")
    assert audio.to_restore((scuf, None))[0] == "hdmi"

    sinks.append("onboard")  # the sound system's history, when Buff remembers nothing
    (tmp_path / "sound-before.json").unlink()
    (tmp_path / "default-nodes").write_text(
        "[default-nodes]\ndefault.configured.audio.sink=" + scuf + "\n"
        "default.configured.audio.sink.1=hdmi\ndefault.configured.audio.sink.0=onboard\n")
    assert audio.to_restore((scuf, None))[0] == "onboard"


def test_sound_commands_answer_untranslated(monkeypatch):
    """pactl says "Mute: ja" in German, "Mute: non" in French: read that way, a muted mic
    looked unmuted and couldn't be switched back on from the controller."""
    import subprocess
    from buff import audio, eq
    seen = []

    def fake(args, **kw):
        seen.append(kw.get("env") or {})
        return subprocess.CompletedProcess(args, 0, "Mute: yes\n", "")
    monkeypatch.setattr(subprocess, "run", fake)
    monkeypatch.setenv("LANG", "de_DE.UTF-8")
    monkeypatch.setenv("LANGUAGE", "de:en")
    monkeypatch.setenv("LC_MESSAGES", "de_DE.UTF-8")
    assert audio.muted("source", "mic") is True
    eq._run("pactl", "info")
    for env in seen:
        assert env.get("LC_ALL") == "C.UTF-8"
        assert "LANGUAGE" not in env and "LC_MESSAGES" not in env


OLD_PACTL = {  # pactl before version 16 (Ubuntu 22.04): no "-f json"
    ("list", "sinks"): "Sink #41\n\tState: RUNNING\n\tName: alsa_output.usb-Scuf_Gaming_x\n"
                       "\tProperties:\n\t\tpriority.session = \"1009\"\n"
                       "Sink #42\n\tName: buff_eq\n",
    ("list", "sink-inputs"): "Sink Input #7\n\tDriver: protocol-native.c\n\tSink: 41\n"
                             "\tProperties:\n\t\tmedia.name = \"Playback\"\n"
                             "\t\tnode.name = \"game\"\n"
                             "Sink Input #8\n\tSink: 41\n\tProperties:\n"
                             "\t\tmedia.name = \"buff-sidetone\"\n"
                             "Sink Input #9\n\tSink: 3\n\tProperties:\n\t\tmedia.name = \"Music\"\n",
}


def test_streams_move_without_json_from_pactl(monkeypatch):
    from buff import audio
    moved = []

    def old_pactl(*args, timeout=5):
        if "-f" in args:
            return None  # "pactl: unrecognized option '-f'"
        if args[1].startswith("move-"):
            moved.append(args[2:])
            return ""
        return OLD_PACTL.get(args[1:])
    monkeypatch.setattr(audio, "_run", old_pactl)
    n = audio.move_streams("alsa_output.usb-Scuf_Gaming_x", "buff_eq")
    assert n == 1 and moved == [("7", "buff_eq")]  # the game's; not Buff's own, not elsewhere


def test_plain_text_list_reads_like_json():
    from buff import audio
    items = audio.parse_list(OLD_PACTL[("list", "sink-inputs")])
    assert items[0] == {"index": 7, "sink": 41,
                        "properties": {"media.name": "Playback", "node.name": "game"}}
    assert [i["index"] for i in items] == [7, 8, 9]


def test_direct_monitor_ignores_filtered_mic(monkeypatch, tmp_path):
    from buff import tuning
    path = tmp_path / "monitor.toml"
    tuning.save(tuning.Config(sidetone=45, sidetone_via="raw", voice="deep"), path)
    cfg = tuning.load(path)
    assert cfg.sidetone_via == "raw" and cfg.voice == "deep"
    calls = []
    monkeypatch.setattr(audio, "set_sidetone", lambda p: None)
    monkeypatch.setattr(audio, "start_soft_sidetone", lambda p, mic: calls.append((p, mic)))
    audio.apply_sidetone(cfg.sidetone, cfg.sidetone_via, "filtered")
    audio.apply_sidetone(30, "buff", "filtered")
    assert calls == [(45, None), (30, "filtered")]


def test_deep_voice_preserves_speech_level(monkeypatch):
    from buff import micfilter as m
    monkeypatch.setattr(m.eq, "plugin", lambda name: name)
    text = m.config("mic", False, "deep")
    assert '"Pitch co-efficient" = 0.9' in text
    assert 'output = "fx0:Output" input = "fx1:In"' in text
    assert 'output = "fx1:Out" input = "fx2:Input"' in text
    assert '"Makeup gain (dB)" = 9' in text
    monkeypatch.setattr(m.eq, "plugin", lambda name: None if name == m.SPEECH_COMPRESSOR else name)
    text = m.config("mic", False, "deep")
    assert 'outputs = [ "fx1:Out" ]' in text and "sc4m" not in text


def test_voice_monitor_uses_short_buffers(monkeypatch):
    from buff import micfilter as m
    monkeypatch.setattr(m.eq, "plugin", lambda name: name)
    live = m.config("mic", True, "deep", monitor=True)
    assert '"Retroactive VAD Grace (ms)" = 0' in live
    assert 'label = pitchScale ' in live
    normal = m.config("mic", True, "deep")
    assert "Retroactive VAD" not in normal and "pitchScaleHQ" in normal
    monkeypatch.setattr(m.eq, "plugin", lambda name: None if name == m.FAST_PITCH else name)
    assert "pitchScaleHQ" in m.config("mic", True, "deep", monitor=True)


def test_sensitivity_and_voice_graphs(monkeypatch, tmp_path):
    from buff import micfilter as m, tuning
    monkeypatch.setattr(m.eq, "plugin", lambda name: name)
    path = tmp_path / "profile.toml"
    tuning.save(tuning.Config(mic_sensitivity=0.75), path)
    assert tuning.load(path).mic_sensitivity == 0.75
    assert [m.threshold(v) for v in (0, .5, .75, 1)] == [99, 50, 25, 0]
    for voice in tuning.VOICES:
        for monitor in (True, False):
            text = m.config("mic", True, voice, 1.23, monitor, .75)
            assert '"VAD Threshold (%)" = 25' in text
            if voice in ("high", "chipmunk", "custom"):
                assert 'label = amPitchshift' in text and 'input = "fx1:In 1"' in text
    monkeypatch.setattr(m.eq, "plugin", lambda name: None if name == m.AM_PITCH else name)
    assert "pitchScaleHQ" in m.config("mic", False, "high", monitor=True)


def test_voice_switch_preserves_virtual_mic(monkeypatch, tmp_path):
    from buff import micfilter as m
    calls = []
    monkeypatch.setattr(m, "CONF", tmp_path / "filter.conf")
    monkeypatch.setattr(m, "mixer_ready", lambda: True)
    monkeypatch.setattr(audio, "_names", lambda kind: [m.NODE])
    monkeypatch.setattr(m.eq, "_run", lambda *args: calls.append(args) or "")
    assert m.start("test", voice="high")
    assert m.start("test", voice="chipmunk")
    assert not any("pactl" in call for call in calls)


def test_controller_boost_round_trip(monkeypatch, tmp_path):
    from buff import tuning
    levels = [100]
    monkeypatch.setattr(audio, "output_in_use", lambda: "out")
    monkeypatch.setattr(audio, "volume", lambda *_: levels[-1])
    def mixer(*args):
        if args[1] == "set-sink-volume":
            levels.append(int(args[-1].rstrip("%")))
    monkeypatch.setattr(audio, "_run", mixer)
    assert audio.nudge_volume(5) == 105
    assert audio.nudge_volume(50) == 150
    assert audio.nudge_volume(-5) == 145
    path = tmp_path / "boost.toml"
    tuning.save(tuning.Config(volume=145), path)
    assert tuning.load(path).volume == 145


def test_changing_voice_keeps_headset_loop(monkeypatch):
    props = {"media.name": audio.SOFT}
    state = {"sinks": [{"index": 1, "name": "headset"}],
             "sources": [{"index": 2, "name": "buff_mic"}],
             "sink-inputs": [{"index": 7, "sink": 1, "properties": props}],
             "source-outputs": [{"index": 8, "source": 2, "properties": props}]}
    monkeypatch.setattr(audio, "_list", state.get)
    monkeypatch.setattr(audio, "sink", lambda: "headset")
    calls = []
    monkeypatch.setattr(audio, "_run", lambda *args: calls.append(args) or "")
    assert audio.start_soft_sidetone(65, "buff_mic")
    assert calls == [("pactl", "set-sink-input-volume", "7", "65%")]
    assert audio._monitor_stream("raw", "headset") is None
    assert audio._monitor_stream("buff_mic", "other") is None


def test_switching_mics_goes_back_for_an_app_left_behind(monkeypatch):
    """The sound system's own move can cross with Buff's and put an app back on the old mic."""
    left, done = [2, 0, 1, 0, 0, 0], []
    monkeypatch.setattr(audio, "defaults", lambda: ("out", "raw"))
    monkeypatch.setattr(audio, "set_defaults", lambda sink, mic: done.append(("default", mic)))
    monkeypatch.setattr(audio, "move_streams", lambda *a: done.append(a) or left.pop(0))
    audio.switch_mic("raw", "buff_mic", sleep=lambda s: None)
    assert done == [("default", "buff_mic")] + [("raw", "buff_mic", "source")] * 5
    done.clear()
    audio.switch_mic(None, "buff_mic")
    assert not done


def _stream(index, percent=100, mute=False, **props):
    return {"index": index, "mute": mute, "volume": {"front-left": {"value_percent": f"{percent}%"}},
            "properties": {k.replace("_", "."): v for k, v in props.items()}}


@pytest.mark.parametrize("props,kind", [
    ({"application.name": "WEBRTC VoiceEngine", "application.process.binary": "Discord"}, "chat"),
    ({"application.name": "Chromium", "application.process.binary": "vesktop"}, "chat"),
    ({"application.name": "Aliens: Fireteam Elite", "application.process.binary": "wine64-preloader"}, "game"),
    ({"application.name": "Chromium", "application.process.binary": "SomeGame"}, "game"),
    ({"application.name": "Discordia"}, "game"), ({"application.name": "Zoombinis"}, "game"),
    ({"application.name": "Firefox", "application.process.binary": "firefox-bin"}, None),
    ({"application.name": "Spotify"}, None), ({"application.name": "x", "media.role": "event"}, None),
    ({"media.name": "buff-sidetone", "node.name": "output.loopback-2460-14"}, None),
    ({"application.name": "pipewire", "node.name": "buff_eq_out"}, None), ({}, None)])
def test_which_streams_are_the_game_and_the_chat(props, kind):
    assert audio.app_kind({"properties": props}) == kind


def test_game_and_chat_volumes(monkeypatch):
    streams = [_stream(1, 99, application_name="A Game"), _stream(2, 40, True, application_name="Mumble"),
               _stream(3, 70, application_name="Spotify"), _stream(4, 120, application_name="A Game")]
    ran = []
    monkeypatch.setattr(audio, "_list", lambda kind: streams)
    monkeypatch.setattr(audio, "_run", lambda *a, **k: ran.append(a[1:]))
    assert audio.app_volumes() == {"game": (120, False), "chat": (40, True)}
    audio.nudge_app_volume("game", 5)  # up to 100%, but one that's louder isn't pulled down
    assert ran == [("set-sink-input-volume", "1", "100%"), ("set-sink-input-volume", "4", "120%")]
    ran.clear()
    audio.nudge_app_volume("chat", -50)
    assert ran == [("set-sink-input-volume", "2", "0%"), ("set-sink-input-mute", "2", "0")]


def test_app_volumes_from_plain_text():
    text = ("Sink Input #7\n\tSink: 41\n\tMute: yes\n\tVolume: front-left: 32768 /  50% / -18.06 dB,"
            "   front-right: 39322 /  60% / -13.31 dB\n\tProperties:\n\t\tapplication.name = \"A Game\"\n")
    s = audio.parse_list(text)[0]
    assert audio.stream_volume(s) == 60 and s["mute"] is True and audio.app_kind(s) == "game"
