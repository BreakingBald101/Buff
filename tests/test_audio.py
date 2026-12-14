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


def test_mic_can_be_boosted_but_headphones_stop_at_100(monkeypatch):
    sent = []
    monkeypatch.setattr(audio, "_run", lambda *a, **k: sent.append(a) or "")
    audio.set_volume("source", "mic", 250)
    audio.set_volume("source", "mic", 900)
    audio.set_volume("sink", "out", 150)
    assert [a[-1] for a in sent] == ["250%", "300%", "100%"]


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
