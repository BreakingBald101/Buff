"""Regression coverage for driver state transitions and interrupted writes."""

import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import zipfile

import pytest

from buff import audio, autoupdate, backup, driver, extras, pins, report, tuning
from buff import stage_install


@pytest.mark.parametrize("right", [False, True])
def test_equal_stick_edges(tmp_path, right):
    c = tuning.Config(deadzone=.5, outer=.5, right_same=False, r_deadzone=.5, r_outer=.5)
    path = tuning.save(c, tmp_path / "c.toml")
    restored = tuning.load(path)
    assert len(restored.problems) == 2
    for cfg in (c, restored):
        assert tuning.stick(16000, 0, cfg, right) == (0, 0)
        assert 0 < tuning.stick(20000, 0, cfg, right)[0] < 32767


def test_a_soundboard_button_from_an_older_buff(tmp_path):
    """The button goes back to its usual job, without a warning, and everything else stays."""
    path = tmp_path / "config.toml"
    sound = "'sound:Say \"Hi\" #1.wav'"
    path.write_text("\n".join([
        "[sticks]", "curve = 1.6",
        "[buttons]", f"A = {sound}", f"PADDLE_L1 = {sound}", 'PADDLE_R1 = "B"',
        "[hold]", f"PADDLE_L2 = {sound}", "[double]", f"G2 = {sound}",
        "[shift_buttons]", f"B = {sound}"]))
    cfg = tuning.load(path)
    assert not cfg.problems and cfg.curve == 1.6 and cfg.buttons["PADDLE_R1"] == "B"
    assert tuning.outputs({"A"}, cfg) == {"A"} and not tuning.outputs({"PADDLE_L1"}, cfg)
    assert not cfg.hold and not cfg.double and not cfg.shift_buttons
    assert "sound:" not in tuning.save(cfg, path).read_text()


def test_first_launch_without_writable_settings(tmp_path):
    path = tmp_path / "blocked"
    path.touch()
    cfg = tuning.load(path / "config.toml")
    assert cfg.problems and cfg.curve == 1


def test_shared_mouse_release_only_last_owner():
    ui = Mock()
    mouse = extras.VirtualMouse(ui)
    a, b = mouse.view(1), mouse.view(2)
    a.buttons({1})
    b.buttons({1})
    a.release()
    assert ui.write.call_count == 1
    b.release()
    assert [args.args[-1] for args in ui.write.call_args_list] == [1, 0]


def test_held_toggle_turbo_and_profile_change():
    s = driver.Session.__new__(driver.Session)
    s.cfg = tuning.Config(toggle=["A"], turbo=["A"])
    s.state = report.State()
    s.latched, s.toggle_down = {"A"}, set()
    s.desktop, s.player = None, extras.MacroPlayer()
    assert s.busy()
    s.player.start([(frozenset({"B"}), 500)], 1)
    s.change_config(tuning.Config())
    assert s.busy() and not s.latched and not s.player.busy
    s.pad, s.kbd, s.mouse = Mock(), Mock(), None
    s.macros_down = set()
    s.menu_button = lambda: "none"
    s.render(1.1)
    s.kbd.show.assert_called_with(set())
    assert not s.busy()


def test_pinned_mixer_follows_pin_and_unpin(monkeypatch, tmp_path):
    path = tuning.save(tuning.Config(rumble=0), tmp_path / "pin.toml")
    slot = driver.Slot(1, Mock(), driver.Mixer())
    slot.session = SimpleNamespace(apply_sleep=lambda: None, apply_lights=lambda: None)
    monkeypatch.setattr(driver, "pinned_path", lambda se: path)
    driver.configure_slot(slot, tuning.Config(rumble=2))
    assert slot.mixer.gain == 0
    monkeypatch.setattr(driver, "pinned_path", lambda se: None)
    driver.configure_slot(slot, tuning.Config(rumble=2))
    assert slot.mixer.gain == 2


@pytest.fixture
def mic(monkeypatch):
    monkeypatch.setattr(driver, "_PTT", {"on": False, "talking": False})
    monkeypatch.setattr(driver, "_talkers", set())
    monkeypatch.setattr(driver, "_original_mutes", {})
    monkeypatch.setattr(driver, "_global", lambda key: False)
    monkeypatch.setattr(audio, "source", lambda: "mic")
    monkeypatch.setattr(audio, "muted", lambda *args: True)
    monkeypatch.setattr(audio, "mic_jobs", lambda f, **kw: f())
    calls = []
    monkeypatch.setattr(audio, "set_muted", lambda kind, name, mute: calls.append(mute))
    return calls


def test_shift_ptt_menu_and_original_mute(mic):
    cfg = tuning.Config(shift_button="PADDLE_L1", shift_buttons={"A": "audio:ptt"})
    driver.ptt_on_connect(tuning.Config(), cfg)
    s = driver.Session.__new__(driver.Session)
    s.state = report.State(pressed={"PADDLE_L1", "A"})
    s.cfg, s.macros_down = cfg, set()
    s.mouse, s.pad, s.kbd = Mock(), Mock(), Mock()
    s.desktop, s.player = None, extras.MacroPlayer()
    s.menu_button = lambda: "none"
    s.render(1)
    assert mic == [True, False]
    driver.push_to_talk(True, "other")
    s.menu_step = lambda *args: True
    s.render(2)
    s.mouse.release.assert_called_once()
    assert driver._PTT["talking"]
    driver.push_to_talk(False, "other")
    assert mic[-1] is True
    driver.apply_ptt()
    assert mic[-1] is True and not driver._talkers


def test_delayed_press_cannot_overtake_release(mic, monkeypatch):
    jobs = audio.SerialJobs("test-mic")
    monkeypatch.setattr(audio, "mic_jobs", jobs)
    entered, resume = threading.Event(), threading.Event()

    def write(kind, name, mute):
        if not mute:
            entered.set()
            resume.wait(2)
        mic.append(mute)

    monkeypatch.setattr(audio, "set_muted", write)
    driver.apply_ptt(tuning.Config(buttons={"A": "audio:ptt"}), wait=2)
    driver.push_to_talk(True)
    assert entered.wait(2)
    driver.push_to_talk(False)
    resume.set()
    jobs(lambda: None, wait=2)
    assert mic == [True, False, True]


@pytest.mark.parametrize("error", [subprocess.CalledProcessError(1, "restart"),
                                   subprocess.TimeoutExpired("restart", 30), None])
def test_update_requires_confirmation(error, monkeypatch):
    monkeypatch.setattr(autoupdate, "idle", lambda: True)
    monkeypatch.setattr(autoupdate.status, "read", lambda: {"version": "old"})
    monkeypatch.setattr(autoupdate.time, "sleep", lambda _: None)
    run, notify = Mock(side_effect=error), Mock()
    monkeypatch.setattr(autoupdate.subprocess, "run", run)
    monkeypatch.setattr(autoupdate, "notify", notify)
    assert not autoupdate.switch_over("new")
    assert run.call_count == 1 and "updated to" not in notify.call_args.args[0]


def test_backup_binary_and_pins(tmp_path):
    home, target, copy = tmp_path / "home", tmp_path / "a.zip", tmp_path / "copy"
    (home / "sounds").mkdir(parents=True)  # an older Buff's soundboard: not a setting any more
    (home / "sounds/chime.wav").write_bytes(b"\xff\x00")
    pins.pin("1b1c:3a08", "app-c++", home / "controllers.json")
    tuning.save(tuning.Config(), home / "profiles/app-c++.toml")
    assert backup.save(target, home) == 2
    assert backup.restore(target, copy) == (2, None)
    for name in backup.files(home):
        assert (home / name).read_bytes() == (copy / name).read_bytes()


def test_bad_second_member_does_not_replace_first(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("# old")
    target = tmp_path / "a.zip"
    with zipfile.ZipFile(target, "w") as z:
        z.writestr(backup.MARK, "")
        z.writestr("config.toml", "# new")
        z.writestr("controllers.json", "{")
    with pytest.raises(ValueError):
        backup.restore(target, tmp_path)
    assert path.read_text() == "# old"


def test_restore_rolls_back_second_write_failure(monkeypatch, tmp_path):
    source, folder = tmp_path / "src", tmp_path / "dest"
    for home in (source, folder):
        home.mkdir()
        (home / "config.toml").write_text("# " + home.name)
        (home / "controllers.json").write_text("{}")
    target = tmp_path / "a.zip"
    backup.save(target, source)
    replace = Path.replace

    def fail_second(self, dest):
        if dest == folder / "controllers.json":
            raise OSError("disk full")
        return replace(self, dest)

    monkeypatch.setattr(Path, "replace", fail_second)
    with pytest.raises(OSError):
        backup.restore(target, folder)
    assert (folder / "config.toml").read_text() == "# dest"


def test_failed_save_preserves_archive(tmp_path, monkeypatch):
    target = tmp_path / "a.zip"
    target.write_bytes(b"original")
    (tmp_path / "config.toml").touch()
    monkeypatch.setattr(zipfile.ZipFile, "write", Mock(side_effect=OSError("disk full")))
    with pytest.raises(OSError):
        backup.save(target, tmp_path)
    assert target.read_bytes() == b"original"


def test_staged_reinstall(tmp_path, monkeypatch):
    src, versions = tmp_path / "src", tmp_path / "versions"
    src.mkdir()
    for name in ("__init__.py", "driver.py", "ui.py", "icon.svg"):
        (src / name).touch()
    stage_install.publish(src, versions, "1")
    driver_file = versions / "current/buff/driver.py"
    (src / "driver.py").write_text("broken =")
    with pytest.raises(SyntaxError):
        stage_install.publish(src, versions, "1")
    assert driver_file.read_text() == ""
    (src / "driver.py").write_text("working = True")
    stage_install.publish(src, versions, "1")
    assert driver_file.read_text() == "working = True"
    monkeypatch.setattr(stage_install.shutil, "copytree", Mock(side_effect=OSError("disk full")))
    with pytest.raises(OSError):
        stage_install.publish(src, versions, "1")
    assert driver_file.read_text() == "working = True"


def test_undo_restore_removes_only_confirmed_files(tmp_path):
    home, source = tmp_path / "home", tmp_path / "source"
    tuning.save(tuning.Config(curve=2), home / "config.toml")
    tuning.save(tuning.Config(), source / "config.toml")
    tuning.save(tuning.Config(), source / "profiles/123.toml")
    archive = tmp_path / "new.zip"
    backup.save(archive, source)
    _, original = backup.restore(archive, home)
    assert (home / "profiles/123.toml").exists()
    tuning.save(tuning.Config(), home / "profiles/456.toml")
    backup.restore(original, home, remove=("profiles/123.toml",))
    assert not (home / "profiles/123.toml").exists()
    assert (home / "profiles/456.toml").exists()
    assert tuning.load(home / "config.toml").curve == 2
