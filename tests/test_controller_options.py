import wave
from types import SimpleNamespace

from buff import audio_tools, driver, extras, pins, tuning


def test_input_options(tmp_path):
    path = tmp_path / "controls.toml"
    cfg = tuning.Config(double={"G2": "A"}, hold={"G2": "B"}, flick=True, turn_pixels=3100)
    tuning.save(cfg, path)
    cfg = tuning.load(path)
    assert not cfg.problems and cfg.flick and cfg.turn_pixels == 3100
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


def test_flick_turn():
    stick = extras.FlickStick()
    assert stick.turn(30000, 0, 2400) == 600
    assert stick.turn(30000, 0, 2400) == 0
    assert stick.turn(0, 30000, 2400) == 600
    assert stick.turn(0, 0, 2400) == 0
    assert stick.turn(-30000, 0, 2400) == -600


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


def test_clip(tmp_path, monkeypatch):
    monkeypatch.setattr(audio_tools.micfilter, "sounds_dir", lambda: tmp_path)
    raw = b"\x00\x01" * 24000
    path = tmp_path / audio_tools.save_recording(raw)
    assert path.stat().st_mode & 0o777 == 0o600
    with wave.open(str(path)) as f:
        assert f.getframerate() == 24000 and f.readframes(24000) == raw


def test_mix(monkeypatch):
    game, chat = (1, "100", "game"), (2, "200", "chat")
    streams = {game: (100, 200), chat: (80,)}
    calls = []
    monkeypatch.setattr(audio_tools, "streams", lambda: streams)
    monkeypatch.setattr(audio_tools.audio, "_run", lambda *cmd: calls.append(cmd) or "")
    assert audio_tools.balance(streams, game, chat, .5)
    assert calls[0][-2:] == ("50", "100") and calls[1][-1] == "80"
    assert not audio_tools.balance(streams, game, game, .5)
    assert not audio_tools.balance(streams, game, (2, "201", "chat"), .5)
    assert len(calls) == 2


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


def test_chat_clients_and_privacy(monkeypatch, tmp_path):
    path = tmp_path / "settings.toml"
    tuning.save(tuning.Config(chat_mic=True), path)
    assert tuning.load(path).chat_mic and not tuning.Config().chat_mic
    raw = {"index": 1, "name": "headset"}
    clean = {"index": 2, "name": "buff_mic"}
    clients = [{"index": n, "source": 1, "properties": {"object.serial": str(n),
                "application.name": name}} for n, name in enumerate(("Discord", "Steam", "Buff"))]
    clients.append({"index": 4, "source": 3, "properties": {"object.serial": "4",
                    "application.name": "Desktop recording"}})
    data = {"sources": [raw, clean, {"index": 3, "name": "desktop.monitor"}],
            "source-outputs": clients}
    monkeypatch.setattr(audio_tools.audio, "_list", data.get)
    calls = []
    monkeypatch.setattr(audio_tools.audio, "_run", lambda *args: calls.append(args) or "")
    found, available = audio_tools.inputs()
    assert available and [k[2] for k in found] == ["Discord", "Steam"]
    discord, steam = found
    assert audio_tools.route_input(discord)
    clients[1]["properties"]["object.serial"] = "new"
    assert not audio_tools.route_input(steam)
    assert calls == [("pactl", "move-source-output", "0", "buff_mic")]
