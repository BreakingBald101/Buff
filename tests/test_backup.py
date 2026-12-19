import zipfile

import pytest

from buff import backup


def _settings(folder):
    (folder / "profiles").mkdir(parents=True)
    (folder / "config.toml").write_text("[sticks]\ndeadzone = 0.1\n")
    (folder / "profiles" / "1091500.toml").write_text("# Buff profile for: Cyberpunk\n")
    (folder / "window.json").write_text("{}")  # not a setting: left out
    (folder / "discover-1.jsonl").write_text("")


def test_backup_round_trip_keeps_the_old_settings(tmp_path):
    home, other = tmp_path / "a", tmp_path / "b"
    _settings(home)
    target = tmp_path / "buff.zip"
    assert backup.save(target, home) == 2
    assert sorted(backup.check(target)) == ["config.toml", "profiles/1091500.toml"]
    other.mkdir()
    (other / "config.toml").write_text("old")
    count, before = backup.restore(target, other)
    assert count == 2 and (other / "profiles" / "1091500.toml").exists()
    assert "deadzone = 0.1" in (other / "config.toml").read_text()
    assert before and zipfile.ZipFile(before).read("config.toml") == b"old"


def test_restore_refuses_other_files_and_paths(tmp_path):
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("hello.txt", "hi")
    with pytest.raises(ValueError):
        backup.check(bad)
    sneaky = tmp_path / "sneaky.zip"
    with zipfile.ZipFile(sneaky, "w") as z:
        z.writestr(backup.MARK, "")
        z.writestr("../../.bashrc", "evil")
        z.writestr("profiles/../../x.toml", "evil")
        z.writestr("config.toml", "[sticks]\n")
    folder = tmp_path / "c"
    folder.mkdir()
    assert backup.restore(sneaky, folder)[0] == 1
    assert not (tmp_path / ".bashrc").exists() and not (tmp_path / "x.toml").exists()


def test_bluetooth_identity_stays_local(tmp_path):
    import json
    from buff import pins
    path = tmp_path / "controllers.json"
    path.write_text('{"powera_bluetooth":"local-only"}')  # (an older Buff's, for another make)
    pins.pin("1b1c:3a08", "p1", path)
    target = tmp_path / "settings.zip"
    backup.save(target, tmp_path)
    for file in (path, target):
        assert file.stat().st_mode & 0o077 == 0
    with zipfile.ZipFile(target) as z:
        assert json.loads(z.read(path.name)) == {"pins": {"1b1c:3a08": "p1"}}
    backup.restore(target, tmp_path)
    assert json.loads(path.read_text())["powera_bluetooth"] == "local-only"
