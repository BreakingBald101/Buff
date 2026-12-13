from pathlib import Path

from buff import profiles, tuning


def test_running_appid_reads_steam_launch(tmp_path: Path):
    (tmp_path / "self").mkdir()
    (tmp_path / "12").mkdir()
    (tmp_path / "12" / "cmdline").write_bytes(b"bash\0-c\0ls\0")
    (tmp_path / "40").mkdir()
    (tmp_path / "40" / "cmdline").write_bytes(b"reaper\0SteamLaunch\0AppId=1091500\0--\0x\0")
    assert profiles.running_appid(tmp_path) == "1091500"
    (tmp_path / "40" / "cmdline").write_bytes(b"reaper\0SteamLaunch\0AppId=0\0")
    assert profiles.running_appid(tmp_path) is None


def test_steam_games_skip_tools_and_cover_every_library(tmp_path: Path):
    root, other = tmp_path / "Steam", tmp_path / "Other"
    for lib in (root, other):
        (lib / "steamapps").mkdir(parents=True)
    (root / "steamapps/libraryfolders.vdf").write_text(
        f'"libraryfolders" {{ "0" {{ "path" "{root}" }} "1" {{ "path" "{other}" }} }}')
    def acf(lib, appid, name):
        (lib / f"steamapps/appmanifest_{appid}.acf").write_text(
            f'"AppState" {{ "appid" "{appid}" "name" "{name}" }}')
    acf(root, 39150, "Far Cry 4")
    acf(other, 1091500, "Cyberpunk 2077")
    acf(root, 1493710, "Proton Experimental")
    assert profiles.steam_games([root]) == {"1091500": "Cyberpunk 2077", "39150": "Far Cry 4"}


def test_profile_round_trip_and_choice(tmp_path: Path):
    c = tuning.Config(rumble=4.0, buttons={"PADDLE_R1": "RS"})
    profiles.save(c, "1091500", "Cyberpunk 2077", tmp_path)
    assert profiles.profiles(tmp_path) == {"1091500": "Cyberpunk 2077"}
    back = tuning.load(profiles.path_for("1091500", tmp_path))
    assert back.rumble == 4.0 and back.buttons["PADDLE_R1"] == "RS" and not back.problems
    default = tmp_path / "config.toml"
    assert profiles.active("1091500", tmp_path, default) == profiles.path_for("1091500", tmp_path)
    assert profiles.active("39150", tmp_path, default) == default
    assert profiles.active(None, tmp_path, default) == default
    profiles.delete("1091500", tmp_path)
    assert profiles.profiles(tmp_path) == {}


def test_a_deleted_profile_is_not_recreated(tmp_path: Path):
    gone = profiles.path_for("1091500", tmp_path / "profiles")
    assert tuning.load(gone) == tuning.Config()
    assert not gone.exists()


def test_programs_get_profiles_too(tmp_path, monkeypatch):
    from buff import tuning
    folder = tmp_path / "profiles"
    profiles.save(tuning.Config(), profiles.app_id("Witcher3.exe"), "The Witcher 3", folder)
    assert profiles.profiles(folder) == {"app-witcher3.exe": "The Witcher 3"}
    proc = tmp_path / "proc"
    (proc / "4242").mkdir(parents=True)
    (proc / "4242" / "cmdline").write_bytes(b"Z:\\\\Games\\\\Witcher3\\\\Witcher3.exe\0-dx12\0")
    assert profiles.running_appid(proc, folder) == "app-witcher3.exe"
    (proc / "4243").mkdir()  # a Steam game wins over a profiled program
    (proc / "4243" / "cmdline").write_bytes(b"/steam/reaper\0SteamLaunch\0AppId=292030\0")
    assert profiles.running_appid(proc, folder) == "292030"
    assert profiles.is_id("app-dolphin-emu") and not profiles.is_id("app-../x")


def test_saving_a_profile_never_leaves_it_empty(tmp_path, monkeypatch):
    """The driver reloads a profile the moment it changes: it must never catch it empty
    or without its name line (that briefly applied every default setting)."""
    from buff import profiles, tuning
    seen = []
    real_replace = profiles.tuning.os.replace

    def watch(src, dst):
        seen.append(Path(src).read_text())
        real_replace(src, dst)
    monkeypatch.setattr(profiles.tuning.os, "replace", watch)
    path = profiles.save(tuning.Config(deadzone=0.1), "123", "My\nGame", tmp_path)
    assert len(seen) == 1  # one step
    text = path.read_text()
    assert text.startswith(profiles.NAME_LINE + "My Game\n")  # a name can't break the file
    assert tuning.load(path).deadzone == 0.1
    assert profiles.profiles(tmp_path) == {"123": "My Game"}
    assert [p.name for p in tmp_path.iterdir()] == ["123.toml"]  # no temporary file left
