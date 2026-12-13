from buff import presets, tuning


def test_every_starter_saves_and_loads_unchanged(tmp_path):
    for name in presets.STARTERS:
        c = presets.starter(tuning.Config(), name)
        path = tmp_path / f"{name}.toml"
        tuning.save(c, path)
        back = tuning.load(path)
        assert not back.problems, (name, back.problems)
        def real(b):  # buttons left at their default don't count
            return {k: v for k, v in b.items() if v not in ("none", k)}
        for field in presets.FEEL:
            a, b = getattr(back, field), getattr(c, field)
            if field == "buttons":
                a, b = real(a), real(b)
            assert a == b, (name, field)


def test_starter_keeps_personal_settings_and_replaces_game_feel():
    mine = tuning.Config(light_mode="colour", light_colour="#ff0000", macros={"1": "A 60"},
                         hair=True, buttons={"G3": "key:F5", "A": "B"}, kbm=True)
    c = presets.starter(mine, "racing")
    assert c.light_mode == "colour" and c.light_colour == "#ff0000" and c.macros == {"1": "A 60"}
    assert not c.hair and not c.kbm
    assert "G3" not in c.buttons and "A" not in c.buttons  # game feel starts fresh
    assert c.buttons["PADDLE_R1"] == "B" and c.buttons["PADDLE_L2"] == "X"
    assert mine.hair and mine.buttons == {"G3": "key:F5", "A": "B"}  # the original is untouched


def test_shooter_aims_with_the_right_stick_only():
    c = presets.starter(tuning.Config(), "shooter")
    assert c.hair and not c.right_same
    assert c.deadzone == 0.0 and c.r_curve == 1.6
    assert {c.buttons[p] for p in presets.PADDLES} == {"A", "B", "X", "Y"}


def test_every_target_is_valid():
    for layout in presets.PADDLE_LAYOUTS.values():
        assert all(tuning.is_target(t) for t in layout.values())
    assert all(tuning.is_target(t) for t in presets.KBM_KEYS.values())
    for name in presets.STARTERS:
        assert all(tuning.is_target(t) for t in presets.starter(tuning.Config(), name).buttons.values())
