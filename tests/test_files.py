"""Every file Buff reads back, damaged every way a crash, a full disk or a hand edit can
leave it: Buff carries on with its defaults. The driver above all: it reads the same file
at every restart, so one that stopped it would stop it for good."""

import pytest

from buff import audio, battery, driver, layout, profiles, status, theme, tuning
from buff.files import read_json

DAMAGED = [b"\xff\xfe\x00garbage\x80", b"", b"[]", b"null", b"1", b'"x"', b"{", b'{"a": [1,',
           b"[[1,2],[3]]", b'{"theme": 5, "accent": 7, "w": "x", "sink": 5}',
           b'{"1": [1,2,"x"]}', b'{"1": 5}', b"[" * 100000]


@pytest.mark.parametrize("data", DAMAGED)
def test_read_json_never_raises_and_keeps_its_shape(tmp_path, data):
    f = tmp_path / "x.json"
    f.write_bytes(data)
    assert isinstance(read_json(f), dict)
    assert isinstance(read_json(f, list), list)
    assert read_json(tmp_path / "missing.json") == {}


@pytest.mark.parametrize("data", DAMAGED)
def test_buff_carries_on_whatever_is_in_its_files(tmp_path, monkeypatch, data):
    monkeypatch.setattr(audio, "_run", lambda *a, **k: None)
    monkeypatch.setattr(audio, "muted", lambda *a: False)

    def damaged(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path
    assert isinstance(status.read(damaged(tmp_path / "status.json")), dict)
    battery.Drain(damaged(tmp_path / "drain.json"))
    monkeypatch.setattr(layout, "LAYOUTS_DIR", tmp_path / "layouts")
    damaged(layout.learned_path(0x1B1C, 0x3A08))
    layout.learned(0x1B1C, 0x3A08)
    damaged(tmp_path / "profiles" / "123.toml")
    profiles.profiles(tmp_path / "profiles")
    profiles.running_appid(folder=tmp_path / "profiles")
    tuning.load(tmp_path / "profiles" / "123.toml")
    theme.Appearance.load(damaged(tmp_path / "appearance.json"))
    monkeypatch.setattr(audio, "REMEMBERED", damaged(tmp_path / "sound-before.json"))
    audio.to_restore((None, None))
    audio.remember(("speakers", "mic"))


@pytest.mark.parametrize("data", DAMAGED)
def test_driver_restart_survives_damaged_rumble_effects(tmp_path, monkeypatch, data):
    """The rumble effects kept across a driver restart: damaged, the pad is still adopted."""
    from buff.rumble import Mixer
    monkeypatch.setattr(driver, "RUNTIME", str(tmp_path))
    monkeypatch.setattr(driver, "EFFECTS_PATH", str(tmp_path / "buff-effects.json"))
    (tmp_path / "buff-effects.json").write_bytes(data)
    monkeypatch.setattr(driver.VirtualPad, "adopt", classmethod(lambda cls, fd: ("pad", fd)))
    assert driver.make_pad(1, Mixer(), {"pad": 3}, True) == ("pad", 3)


def test_driver_problems_reach_the_problem_report(tmp_path, monkeypatch):
    """The error behind "Buff hit a problem" must be in the report that notice asks for,
    even after it has scrolled out of the system log."""
    from buff import diagnose
    monkeypatch.setattr(diagnose, "DRIVER_PROBLEMS", tmp_path / "driver-problems.log")
    monkeypatch.setattr(diagnose, "_run", lambda *a, **k: "")
    monkeypatch.setattr(diagnose.glob, "glob", lambda pattern: [])  # not this machine's devices
    monkeypatch.setattr(driver, "_TROUBLE", {"told": True})
    try:
        {}["missing"]
    except KeyError:
        driver.trouble("player 1's poll_battery", now=5.0)
    text = diagnose.report()
    assert "player 1's poll_battery" in text and "KeyError: 'missing'" in text


def test_problem_file_stays_small(tmp_path, monkeypatch):
    from buff import diagnose
    monkeypatch.setattr(diagnose, "PROBLEMS_MAX", 2000)
    f = tmp_path / "p.log"
    for i in range(200):
        diagnose.note_problem(f"place {i}", "Traceback\n  boom\n", f)
    text = f.read_text()
    assert f.stat().st_size < 2200 and text.startswith("--- ") and "place 199" in text
