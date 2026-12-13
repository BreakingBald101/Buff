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
