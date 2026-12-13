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
