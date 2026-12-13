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
