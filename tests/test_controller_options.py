from types import SimpleNamespace

from buff import driver, pins, tuning


def test_input_options(tmp_path):
    path = tmp_path / "controls.toml"
    cfg = tuning.Config(double={"G2": "A"}, hold={"G2": "B"})
    tuning.save(cfg, path)
    cfg = tuning.load(path)
    assert not cfg.problems
    assert cfg.double == {"G2": "A"}
    assert not any(k == "G2" for k, job in tuning.conflicts(cfg))
    assert any(k == "G2" for k, job in tuning.conflicts(cfg, {"G2"}))
    actions = tuning.TapHold()
    apply = lambda pressed, t: actions.apply({"G2"} if pressed else set(), cfg, t)
    assert apply(True, 0) == apply(False, .1) == (set(), set())
    assert apply(True, .2) == (set(), {"A"})
    apply(False, .3)
    assert apply(False, .6) == (set(), set())
    apply(True, 1)
    assert apply(True, 1.3) == (set(), {"B"})
    apply(False, 1.4)
    apply(True, 2)
    apply(False, 2.1)
    assert apply(False, 2.4) == ({"G2"}, set())


def test_local_identity(tmp_path, monkeypatch):
    monkeypatch.setattr(pins, "CHOICES", tmp_path / "controllers.json")
    key = pins.instance_key("pad", "unit-alpha")
    assert key and "unit-alpha" not in key and key == pins.instance_key("pad", "unit-alpha")
    assert key != pins.instance_key("pad", "unit-beta")
    assert key != pins.instance_key("pad", "unit-alpha", tmp_path / "other")
    assert pins.instance_key("pad", "000000") is None
    assert (tmp_path / "device-key").stat().st_mode & 0o777 == 0o600
    pins.pin(key, "profile1", tmp_path / "local-pins.json")
    assert pins.controller_pin("pad", key) == "profile1"


def test_mic_recovery(monkeypatch):
    job = object()
    session = SimpleNamespace(monitor_job=job, sound_lead=lambda: True,
                              cfg=tuning.Config(noise_filter=True, sidetone=0))
    calls = []
    monkeypatch.setattr(driver.micfilter, "available", lambda: True)
    monkeypatch.setattr(driver.micfilter, "running", lambda: True)
    monkeypatch.setattr(driver.audio, "source", lambda: "headset")
    monkeypatch.setattr(driver.audio, "_names", lambda kind: [])
    monkeypatch.setattr(driver, "apply_mic_filter", lambda cfg, repair: calls.append(repair))
    driver.recover_mic(session, object())
    driver.recover_mic(session, job)
    assert calls == [True]


def test_chat_mic_setting(tmp_path):
    path = tmp_path / "settings.toml"
    tuning.save(tuning.Config(chat_mic=True), path)
    assert tuning.load(path).chat_mic and not tuning.Config().chat_mic


def test_settings_from_a_build_with_flick_stick(tmp_path):
    path = tmp_path / "old.toml"
    path.write_text("[flick]\nenabled = true\nturn_pixels = 3100\n[sticks]\ncurve = 1.6\n")
    cfg = tuning.load(path)
    assert cfg.curve == 1.6 and not cfg.problems
