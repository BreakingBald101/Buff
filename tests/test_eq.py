import json

from buff import driver, eq, tuning


def test_config_has_every_band_for_each_ear_and_turns_down_boosts():
    text = eq.config([6, 0, 0, 0, 0, 0, 0, 0, 0, -20], "alsa_output.usb-Scuf_Gaming_x")
    for side in "LR":
        for i, hz in enumerate(eq.BANDS):
            assert f'name = band{side}{i} ' in text
        assert f'name = pre{side} ' in text
    assert all(f'"Freq" = {hz:.1f}' in text for hz in eq.BANDS)
    assert '"Gain" = -12.00' in text  # clamped
    assert '"Gain 1" = 0.5012' in text  # 6 dB of boost: everything down 6 dB first
    assert 'target.object = "alsa_output.usb-Scuf_Gaming_x"' in text
    assert text.count("{") == text.count("}")
    # an input and an output for each ear: without naming them PipeWire passes silence
    assert 'inputs = [ "preL:In 1" "preR:In 1" ]' in text
    assert 'outputs = [ "bandL9:Out" "bandR9:Out" ]' in text
    assert eq.layout(False, False) in text and "convolver" not in text and "sc4" not in text


def test_surround_takes_eight_channels_through_head_responses():
    text = eq.config([0] * 10, "hs", surround=True)
    assert "audio.channels = 8" in text and "FL FR FC LFE RL RR SL SR" in text
    assert text.count("label = convolver") == 16  # each speaker to each ear
    for _, name, _ in eq.SPEAKERS:
        assert (eq.HRIR / f"{name}.wav").exists()
    assert '"mixL:In 8"' in text and '"mixR:In 1"' in text
    assert eq.layout(True, False) in text and text.count("{") == text.count("}")


def test_night_mode_adds_the_compressor_at_the_end():
    text = eq.config([0] * 10, "hs", night=True)
    assert "label = sc4" in text and '"bandL9:Out" input = "night:Left input"' in text
    assert 'outputs = [ "night:Left output" "night:Right output" ]' in text


def test_flat_needs_no_turning_down():
    assert eq.preamp(eq.PRESETS["Flat"]) == 1.0
    assert all(len(v) == 10 and all(-12 <= g <= 12 for g in v) for v in eq.PRESETS.values())


def test_finds_its_sound_device():
    dump = json.dumps([
        {"id": 5, "type": "PipeWire:Interface:Node", "info": {"props": {"node.name": "other"}}},
        {"id": 62, "type": "PipeWire:Interface:Node", "info": {"props": {"node.name": "buff_eq"}}},
    ])
    assert eq.node_id(dump) == 62
    assert eq.node_id("[]") is None and eq.node_id("not json") is None


def test_eq_settings_round_trip(tmp_path):
    path = tmp_path / "c.toml"
    bands = [6, 5, 4, 2, 0, 0, 0, 0, -1.5, 0]
    tuning.save(tuning.Config(eq=True, eq_bands=bands), path)
    c = tuning.load(path)
    assert (c.eq, c.eq_bands, c.problems) == (True, [float(b) for b in bands], [])
    path.write_text(path.read_text().replace("eq_bands = [6", "eq_bands = [60"))
    assert "eq_bands" in tuning.load(path).problems[0]


def test_switching_on_and_off_moves_the_sound(monkeypatch):
    calls, state = [], {"running": False, "default": "headset"}
    monkeypatch.setattr(driver.audio, "sink", lambda: "headset")
    monkeypatch.setattr(driver.audio, "defaults", lambda: (state["default"], "mic"))
    monkeypatch.setattr(driver.audio, "set_defaults",
                        lambda o, m: (calls.append(("default", o)), state.update(default=o)))
    monkeypatch.setattr(driver.audio, "move_streams", lambda a, b, *k: calls.append(("move", a, b)))
    monkeypatch.setattr(driver.eq, "running", lambda: state["running"])
    monkeypatch.setattr(driver.eq, "current", lambda *a: True)
    monkeypatch.setattr(driver.eq, "node_id", lambda: 1 if state["running"] else None)
    monkeypatch.setattr(driver.eq, "start", lambda g, s, *a: (calls.append(("start", s)), state.update(running=True)))
    monkeypatch.setattr(driver.eq, "set_live", lambda g: calls.append(("live",)))
    monkeypatch.setattr(driver.eq, "stop", lambda: (calls.append(("stop",)), state.update(running=False)))
    driver.apply_eq(tuning.Config(eq=True))
    assert calls == [("start", "headset"), ("move", "headset", "buff_eq"), ("default", "buff_eq")]
    calls.clear()
    driver.apply_eq(tuning.Config(eq=True))  # a settings change while it runs
    assert calls[0] == ("live",) and ("start", "headset") not in calls
    calls.clear()
    driver.apply_eq(tuning.Config(eq=False))
    assert calls == [("default", "headset"), ("move", "buff_eq", "headset"), ("stop",)]
