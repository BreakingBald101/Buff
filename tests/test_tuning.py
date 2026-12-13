from buff import tuning


def test_shared_settings_that_type_are_spelled_out():
    c = tuning.Config(buttons={"G1": "key:F5", "PADDLE_L1": "macro:1", "G2": "A"},
                      macros={"1": "A 60, key:LEFTCTRL+key:T 50"})
    lines = tuning.keyboard_use(c)
    assert lines == ["G1 presses the F5 key",
                     "PADDLE_L1 plays macro 1, which presses LEFTCTRL, T"]
    assert tuning.keyboard_use(tuning.Config(buttons={"G2": "A"})) == []
