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
