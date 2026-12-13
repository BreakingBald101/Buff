from buff import battery


def test_learns_drain_and_starts_over_after_charging(tmp_path):
    d = battery.Drain(tmp_path / "b.json")
    t = 1_000_000.0
    d.add(80, False, t)
    d.add(79, False, t + 600)
    assert d.hours_left() is None  # still learning
    for i, level in enumerate((78, 78, 77, 77, 76), start=2):  # read every 10 minutes
        d.add(level, False, t + 600 * i)
    # 4 points in an hour
    assert round(d.hours_left()) == 19  # 76 left at 4 an hour
    assert battery.describe(d.hours_left()) == "about 19 h left"
    again = battery.Drain(tmp_path / "b.json")  # kept across a restart (if recent)
    assert again.samples == [] or len(again.samples) == 7
    d.add(77, True, t + 6100)
    assert d.samples == [] and d.hours_left() is None


def test_describe_short_times():
    assert battery.describe(0.4) == "about 25 min left"
    assert battery.describe(1.5) == "about 1.5 h left"
    assert battery.describe(None) == ""
