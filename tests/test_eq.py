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


class PretendSound:
    """The sound system as far as follow_sound sees it: outputs, the default, the chain."""

    def __init__(self, monkeypatch, outputs, default):
        self.outputs, self.default = list(outputs), default
        self.running, self.target, self.calls = False, None, []
        a, e = driver.audio, driver.eq
        monkeypatch.setattr(a, "outputs", lambda: list(self.outputs))
        monkeypatch.setattr(a, "defaults", lambda: (self.default, "mic"))
        monkeypatch.setattr(a, "set_defaults", lambda o, m: self.set_default(o))
        monkeypatch.setattr(a, "move_streams", lambda x, y, *k: self.calls.append(("move", x, y)))
        monkeypatch.setattr(a, "remember", lambda d: None)
        monkeypatch.setattr(a, "to_restore", lambda before: ("speakers", "mic"))
        monkeypatch.setattr(e, "running", lambda: self.running)
        monkeypatch.setattr(e, "current", lambda *k: True)
        monkeypatch.setattr(e, "node_id", lambda: 1 if self.running else None)
        monkeypatch.setattr(e, "target", lambda: self.target if self.target in self.outputs else None)
        monkeypatch.setattr(e, "start", self.start)
        monkeypatch.setattr(e, "retarget", self.retarget)
        monkeypatch.setattr(e, "set_live", lambda g: self.calls.append(("live",)))
        monkeypatch.setattr(e, "stop", self.stop)
        driver.SOUND["gains"] = None

    def set_default(self, name):
        if name:
            self.calls.append(("default", name))
            self.default = name

    def start(self, gains, out, *k):
        self.calls.append(("start", out))
        self.running, self.target = True, out
        return True

    def retarget(self, out):
        self.calls.append(("to", out))
        self.target = out
        return True

    def stop(self):
        self.calls.append(("stop",))
        self.running = False


def test_buffs_sound_follows_the_output_in_use(monkeypatch):
    """The equalizer, surround and night mode work on whatever the person listens on, and
    carry over when they pick another output or a headset goes into the controller."""
    snd = PretendSound(monkeypatch, ["insignia", "speakers", "scuf_headset"], "insignia")
    on = tuning.Config(eq=True)
    driver.follow_sound(on)  # on the Bluetooth headset in use
    assert snd.calls == [("start", "insignia"), ("move", "insignia", "buff_eq")]
    assert snd.default == "insignia"
    snd.calls.clear()
    driver.follow_sound(on)
    assert snd.calls == [("move", "insignia", "buff_eq")]  # new playback on the same output
    snd.default = "speakers"  # picked in the desktop's sound settings
    driver.follow_sound(on)
    assert ("to", "speakers") in snd.calls and snd.default == "speakers"
    snd.calls.clear()
    snd.default = "scuf_headset"  # a headset into the controller (Buff picks it)
    driver.follow_sound(on)
    assert ("to", "scuf_headset") in snd.calls and snd.default == "scuf_headset"
    snd.calls.clear()
    snd.default = "speakers"
    snd.outputs.remove("scuf_headset")  # the controller switched off: what to fall back on
    driver.follow_sound(on)
    assert snd.calls[0] == ("to", "speakers") and snd.default == "speakers"
    snd.calls.clear()
    driver.follow_sound(tuning.Config(eq=True, eq_bands=[3.0] + [0.0] * 9))  # a slider moved
    assert snd.calls == [("live",), ("move", "speakers", "buff_eq")]
    snd.calls.clear()
    driver.follow_sound(tuning.Config(eq=False))  # all off: straight to the speakers again
    assert snd.calls == [("move", "buff_eq", "speakers"), ("stop",)]
    snd.calls.clear()
    driver.follow_sound(tuning.Config(eq=False))
    assert snd.calls == []


def test_volume_is_of_the_output_in_use(monkeypatch):
    """The volume buttons changed the controller's headset jack even with the sound on
    Bluetooth headphones (seen while playing): now whatever is being listened on."""
    from buff import audio, eq
    state = {"default": "insignia"}
    monkeypatch.setattr(audio, "defaults", lambda: (state["default"], "mic"))
    monkeypatch.setattr(audio, "sink", lambda: "scuf_headset")
    monkeypatch.setattr(eq, "target", lambda: "speakers")
    assert audio.output_in_use() == "insignia"
    state["default"] = "buff_eq"  # through Buff's sound chain: where it sends it
    assert audio.output_in_use() == "speakers"
    monkeypatch.setattr(eq, "target", lambda: None)
    assert audio.output_in_use() == "scuf_headset"


def test_what_wakes_the_sound_follower():
    """Outputs coming and going and the default changing do; volume and streams don't
    (games open and close streams all the time)."""
    from buff import audio
    assert audio.wakes_follow("Event 'new' on sink #80836")
    assert audio.wakes_follow("Event 'remove' on sink #48056")
    assert audio.wakes_follow("Event 'change' on server #4294967295")
    assert not audio.wakes_follow("Event 'change' on sink #48056")  # a volume change
    assert audio.wakes_follow("Event 'new' on sink-input #83411")
    assert not audio.wakes_follow("Event 'change' on sink-input #83411")
    assert not audio.wakes_follow("Event 'remove' on source-output #12")


def test_effects_failure_keeps_physical_playback(monkeypatch):
    snd = PretendSound(monkeypatch, ["speakers"], "speakers")
    driver.follow_sound(tuning.Config(eq=True))
    snd.calls.clear()
    monkeypatch.setattr(driver.eq, "current", lambda *args: False)
    monkeypatch.setattr(driver.eq, "start", lambda *args: False)
    monkeypatch.setattr(driver.eq, "node_id", lambda: None)
    monkeypatch.setattr(driver.time, "sleep", lambda _: None)
    driver.follow_sound(tuning.Config(eq=True, surround=True))
    assert snd.default == "speakers"
    assert ("move", "buff_eq", "speakers") in snd.calls
    assert ("move", "speakers", "buff_eq") not in snd.calls


def test_tray_selection_wins_during_effects_restart(monkeypatch):
    snd = PretendSound(monkeypatch, ["headphones", "speakers"], "headphones")

    def start(*args):
        snd.start(*args)
        snd.default = "speakers"
        return True

    monkeypatch.setattr(driver.eq, "start", start)
    cfg = tuning.Config(eq=True)
    driver.follow_sound(cfg)
    assert snd.calls == [("start", "headphones")]
    driver.follow_sound(cfg)
    assert snd.target == snd.default == "speakers"
    assert not any(call[0] == "default" for call in snd.calls)


def test_jack_and_tray_share_output_with_effects(monkeypatch):
    from test_driver import _session_with
    audio = driver.audio
    jack = audio.SINK_PREFIX + "test"
    snd = PretendSound(monkeypatch, ["bluetooth", "speakers", jack], "bluetooth")
    cfg = tuning.Config(eq=True, switch_audio=True)
    monkeypatch.setitem(driver.SOUND, "cfg", cfg)
    monkeypatch.setattr(audio, "serial", lambda fn, wait=0: fn())
    monkeypatch.setattr(audio, "sink", lambda: jack)
    monkeypatch.setattr(audio, "source", lambda: None)
    monkeypatch.setattr(audio, "to_restore", lambda before: before)
    monkeypatch.setattr(audio, "apply_sidetone", lambda *args: None)
    monkeypatch.setattr(driver, "apply_mic_filter", lambda cfg: None)
    monkeypatch.setattr(driver.micfilter, "running", lambda: False)
    se = _session_with(cfg)
    out = bytes([6]) + bytes(10) + bytes([0x80]) + bytes(4)
    plugged = out[:15] + bytes([0x80])
    driver.follow_sound()
    se.watch_headset(plugged)
    assert snd.default == snd.target == jack
    se.watch_headset(out)
    assert snd.default == snd.target == "bluetooth"
    se.watch_headset(plugged)
    assert snd.default == snd.target == jack
    snd.default = "speakers"
    driver.follow_sound()
    se.watch_headset(out)
    assert snd.default == snd.target == "speakers"
