from buff import cli, status


def test_profile_commands(tmp_path, monkeypatch, capsys):
    choice = tmp_path / "choice"
    monkeypatch.setattr(status, "CHOICE_PATH", choice)
    monkeypatch.setattr(status.choose, "__defaults__", (choice, None))
    monkeypatch.setattr(status.choice, "__defaults__", (choice,))
    monkeypatch.setattr(cli.profiles, "profiles", lambda: {"1091500": "Cyberpunk 2077"})
    monkeypatch.setattr(status, "read", lambda: {})
    assert cli.main(["profile", "cyber"]) == 0 and status.choice() == "1091500"
    assert cli.main(["profile", "next"]) == 0 and status.choice() == status.DEFAULT
    assert cli.main(["profile", "auto"]) == 0 and status.choice() == status.AUTO
    assert cli.main(["profile", "nothing-like-this"]) == 1
    assert cli.main(["status"]) == 1  # no driver running
    assert cli.main(["bogus"]) == 2
    assert "buff status" in capsys.readouterr().err


def test_driver_held_by_the_app_comes_back_if_the_app_dies(tmp_path):
    """The app stops the driver while its layout tool is open. If the app crashes there,
    the driver must start again: with the hide rule, games would see no controller."""
    from buff import programs
    marker = tmp_path / "held"
    marker.write_text("4242")
    started, alive = [], [True, True, False]
    assert programs.watch_held(str(marker), 4242, alive=lambda pid: alive.pop(0),
                               start=lambda: started.append(1), sleep=lambda s: None)
    assert started == [1] and not marker.exists()


def test_driver_handed_back_normally_is_left_alone(tmp_path):
    """Closed the tool the usual way (marker gone): a later stop by hand must stick."""
    from buff import programs
    marker = tmp_path / "held"
    marker.write_text("4242")
    started = []

    def tool_closed(_s):
        marker.unlink()
    assert not programs.watch_held(str(marker), 4242, alive=lambda pid: True,
                                   start=lambda: started.append(1), sleep=tool_closed)
    assert started == []
