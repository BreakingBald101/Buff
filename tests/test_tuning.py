from buff import tuning


def test_shared_settings_that_type_are_spelled_out():
    c = tuning.Config(buttons={"G1": "key:F5", "PADDLE_L1": "macro:1", "G2": "A"},
                      macros={"1": "A 60, key:LEFTCTRL+key:T 50"})
    lines = tuning.keyboard_use(c)
    assert lines == ["G1 presses the F5 key",
                     "PADDLE_L1 plays macro 1, which presses LEFTCTRL, T"]
    assert tuning.keyboard_use(tuning.Config(buttons={"G2": "A"})) == []


def test_shift_layout_and_sniper():
    c = tuning.Config(shift_button="PADDLE_L1", shift_buttons={"A": "key:F5"},
                      sniper_button="PADDLE_R1", sniper_speed=0.5)
    assert tuning.outputs({"A"}, c) == {"A"}
    assert tuning.outputs({"A", "PADDLE_L1"}, c) == {"key:F5"}  # shifted
    assert tuning.outputs({"B", "PADDLE_L1"}, c) == {"B"}  # not in the second layout
    assert tuning.sticks(0, 0, 20000, 0, set(), c) == (0, 0, 20000, 0)
    assert tuning.sticks(0, 0, 20000, 0, {"PADDLE_R1"}, c) == (0, 0, 10000, 0)
    assert tuning.outputs({"PADDLE_R1"}, c) == set()  # holding it presses nothing


def test_swapped_sticks_and_main_buttons():
    c = tuning.Config(swap_sticks=True, buttons={"A": "B", "B": "A"})
    assert tuning.sticks(100, 200, 300, 400, set(), c) == (300, 400, 100, 200)
    assert tuning.outputs({"A"}, c) == {"B"}


def test_battery_saving_lights():
    c = tuning.Config(light_mode="colour", light_colour="#ffffff", dim_idle=2)
    assert tuning.light_rgb(c) == (255, 255, 255)
    assert tuning.light_rgb(c, dim=True) == (38, 38, 38)
    assert not tuning.dim_light(c, 60, 80, False)
    assert tuning.dim_light(c, 121, 80, False)  # idle over 2 minutes
    assert tuning.dim_light(c, 0, 15, False)  # low battery
    assert not tuning.dim_light(c, 0, 15, True)  # ...but charging


def test_separate_left_right_and_up_down_speed():
    c = tuning.Config(x_speed=0.5, y_speed=2.0)
    x, y = tuning.stick(20000, 10000, c)
    assert x < 20000 * 0.75 and y > 10000 * 1.4  # slower part way; above 100%: sooner
    assert tuning.stick(32767, 32767, c) == (32767, 32767)  # full push: full, either way
    assert tuning.stick(0, 0, c) == (0, 0)
    # with a dead zone and curve, speed is applied after the shaping
    shaped = tuning.stick(30000, 0, tuning.Config(deadzone=0.1))
    slowed = tuning.stick(30000, 0, tuning.Config(deadzone=0.1, x_speed=0.5))
    assert slowed[0] < shaped[0]


def test_a_slower_stick_still_reaches_full_tilt():
    """Speed 0.85 capped the stick at 85%: Red Dead Redemption 2's weapon wheel, which
    selects near the edge, ignored the right stick. Below 1 now slows the middle only."""
    c = tuning.Config(x_speed=0.85, y_speed=0.85)
    assert tuning.stick(32767, 0, c) == (32767, 0)
    assert tuning.stick(-32768, 0, c)[0] <= -32767
    outs = [tuning.speed(v / 100, 0.5) for v in range(0, 101)]
    assert all(b > a for a, b in zip(outs, outs[1:]))  # always further for a further push
    assert abs(tuning.speed(0.1, 0.5) - 0.05) < 0.01  # half as fast near the centre
    assert tuning.speed(-0.5, 0.5) == -tuning.speed(0.5, 0.5)


def test_right_stick_speed_only_when_separate():
    c = tuning.Config(right_same=False, r_x_speed=1.0, r_y_speed=0.5, x_speed=0.25)
    slow_r = tuning.stick(0, 20000, c, right=True)[1]
    assert slow_r < 20000 and tuning.stick(20000, 0, c, right=True) == (20000, 0)
    slow_l = tuning.stick(20000, 0, c)[0]
    assert slow_l < slow_r  # the left stick's own, slower speed
    c.right_same = True
    assert tuning.stick(20000, 0, c, right=True) == (slow_l, 0)


def test_speeds_save_and_load(tmp_path):
    p = tmp_path / "config.toml"
    tuning.save(tuning.Config(x_speed=1.5, y_speed=0.75, right_same=False, r_y_speed=0.5), p)
    c = tuning.load(p)
    assert (c.x_speed, c.y_speed, c.r_x_speed, c.r_y_speed) == (1.5, 0.75, 1.0, 0.5)
    assert not c.problems


def test_anti_deadzone_skips_the_games_own_dead_zone():
    c = tuning.Config(anti=0.2)
    x, _ = tuning.stick(3000, 0, c)        # a small push...
    assert x > 0.2 * 32767 * 0.99          # ...comes out past 20%
    assert tuning.stick(800, 0, c) == (0, 0)  # resting wobble is never boosted into drift
    assert tuning.stick(32767, 0, c)[0] == 32767
    r = tuning.Config(right_same=False, r_anti=0.3)
    assert tuning.stick(3000, 0, r)[0] == 3000      # left stick untouched
    assert tuning.stick(3000, 0, r, right=True)[0] > 0.3 * 32767 * 0.99


def test_tap_and_hold():
    c = tuning.Config(buttons={"PADDLE_L1": "X"}, hold={"PADDLE_L1": "Y"})
    th = tuning.TapHold()
    press = {"PADDLE_L1"}
    # a quick tap: nothing while down, then the normal action briefly on release
    assert tuning.outputs(th.apply(press, c, 0.0)[0], c) == set()
    eff, held = th.apply(set(), c, 0.1)
    assert tuning.outputs(eff, c) == {"X"} and held == set()
    eff, held = th.apply(set(), c, 0.3)
    assert tuning.outputs(eff, c) == set() and not th.busy
    # a hold: the hold action from a quarter second, for as long as it's held
    assert th.apply(press, c, 1.0)[1] == set()
    eff, held = th.apply(press, c, 1.3)
    assert held == {"Y"} and tuning.outputs(eff, c) == set()
    eff, held = th.apply(set(), c, 2.0)
    assert held == set() and tuning.outputs(eff, c) == set()  # no tap after a hold


def test_new_settings_save_and_load(tmp_path):
    p = tmp_path / "config.toml"
    tuning.save(tuning.Config(anti=0.15, right_same=False, r_anti=0.25, rumble_heavy=0.5,
                              rumble_light=1.5, kbm=True, look_speed=2.0,
                              hold={"PADDLE_R2": "key:G", "G1": "macro:2"},
                              buttons={"PADDLE_R2": "RB"}), p)
    c = tuning.load(p)
    assert (c.anti, c.r_anti, c.rumble_heavy, c.rumble_light) == (0.15, 0.25, 0.5, 1.5)
    assert c.kbm and c.look_speed == 2.0
    assert c.hold == {"PADDLE_R2": "key:G", "G1": "macro:2"} and c.buttons["PADDLE_R2"] == "RB"
    assert not c.problems


def test_each_section_is_named_first_by_its_own_heading():
    # Saving finds a section by its first mention, so a comment mustn't name it earlier.
    text = tuning.DEFAULT_TEXT
    for section in ("[buttons]", "[hold]", "[sticks]", "[right_stick]", "[rumble]", "[keyboard_mode]"):
        assert text.index(section) == text.index("\n" + section + "\n") + 1, section


def test_a_broken_settings_file_never_stops_buff(tmp_path):
    """Found by stress testing: bad bytes, and a section written as a plain value."""
    p = tmp_path / "config.toml"
    p.write_bytes(b'[sticks]\ndeadzone = 0.1\n\xff\xfe')
    c = tuning.load(p)
    assert c.problems and c.deadzone == 0.0  # defaults, with a note
    p.write_text('buttons = [1, 2]\nhold = 3\n[sticks]\ndeadzone = 0.1\n')
    c = tuning.load(p)
    assert c.deadzone == 0.1  # the rest still counts
    assert any("[buttons]" in x for x in c.problems) and any("[hold]" in x for x in c.problems)


def test_overlay_checks_unsaved_history_settings():
    import pytest
    pytest.importorskip("PySide6")
    from buff import overlay
    v = overlay.history_value
    assert v("rows", 99) == 30 and v("rows", "9") is None and v("rows", True) is None
    assert v("opacity", float("nan")) is None and v("opacity", 0.1) == 0.3
    assert v("size", {"x": 1}) is None and v("size", "large") == "large"
    assert v("position", "moon") is None and v("timing", 1) is None


def test_every_stick_setting_still_reaches_full_tilt():
    """Wheel menus (and full-speed running) need a full push to reach the edge, in any
    kind of game: no mix of the stick settings may stop it, or make a further push give
    less. (Sniper mode, a deliberate slow-down while its button is held, isn't a setting
    of the stick's shape.)"""
    import itertools
    import math
    dzs, outers, curves = (0, 0.05, 0.2, 0.5), (0.5, 0.8, 1.0), (0.5, 1.0, 1.5, 3.0)
    speeds, antis = (0.25, 0.6, 1.0, 1.5, 2.0), (0, 0.1, 0.4)
    for dz, outer, curve, xs, ys, anti in itertools.product(dzs, outers, curves, speeds, speeds, antis):
        if dz >= outer:
            continue
        c = tuning.Config(deadzone=dz, outer=outer, curve=curve, x_speed=xs, y_speed=ys, anti=anti)
        for angle in range(0, 360, 15):
            fx, fy = math.cos(math.radians(angle)), math.sin(math.radians(angle))
            x, y = tuning.stick(round(fx * 32767), round(fy * 32767), c)
            assert math.hypot(x, y) >= 0.97 * 32767, (dz, outer, curve, xs, ys, anti, angle, x, y)
        last = -1
        for v in range(0, 32768, 1024):  # pushing further never gives less
            out = tuning.stick(v, 0, c)[0]
            assert out >= last, (dz, outer, curve, xs, anti, v)
            last = out


def test_speed_keeps_the_direction_of_a_push():
    """Applied to each direction on its own, a slower speed bent a push at 15 degrees to
    about 5: a wheel menu would pick the wrong item."""
    import math
    for c in (tuning.Config(x_speed=0.5, y_speed=0.5),
              tuning.Config(x_speed=0.5, y_speed=0.5, deadzone=0.1, curve=1.5)):
        for angle in (15, 40, 75, 200):
            fx, fy = math.cos(math.radians(angle)), math.sin(math.radians(angle))
            for push in (0.4, 0.8, 1.0):
                x, y = tuning.stick(round(fx * push * 32767), round(fy * push * 32767), c)
                got = math.degrees(math.atan2(y, x)) % 360
                assert abs(got - angle) < 1, (angle, push, got)
