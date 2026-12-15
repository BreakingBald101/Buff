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


def test_charge_watch_states():
    from buff import battery as b
    w = b.ChargeWatch()
    assert w.state(0)[0] == b.UNKNOWN
    w.update(40, 2, wired=False, now=0)
    assert w.state(0)[0] == b.DRAINING
    w.update(40, 1, wired=True, now=0)
    assert w.state(60)[0] == b.CHARGING
    w.update(45, 1, wired=True, now=600)
    assert w.state(600 + b.STALL - 1)[0] == b.CHARGING
    assert w.state(600 + b.STALL)[0] == b.PROBLEM  # charging, but stuck at 45%
    w.update(100, 3, wired=True, now=5000)
    assert w.state(5000) == (b.FULL, "Fully charged.")
    w.update(80, 2, wired=True, now=6000)  # on a cable, not charging
    assert w.state(6000 + b.CABLE_GRACE - 1)[0] == b.DRAINING
    assert w.state(6000 + b.CABLE_GRACE)[0] == b.PROBLEM
    w.update(80, 7, wired=False, now=7000)  # a code the controller shouldn't send
    assert w.state(7000)[0] == b.PROBLEM and "code 7" in w.state(7000)[1]
    for _ in range(b.READ_FAILS):
        w.failed()
    assert "Can't read" in w.state(7000)[1]
    w.update(80, 2, wired=False, now=7100)
    assert w.state(7100)[0] == b.DRAINING  # answering again


def test_a_garbled_battery_reading_needs_a_second_one(monkeypatch):
    """At 43% the SCUF once reported 0% and a charging fault: Buff warned "Plug it in now"
    in a notification that stayed up until clicked."""
    from buff import driver, status
    from test_driver import _session_with
    from buff import tuning
    said = []
    monkeypatch.setattr(status, "notify", lambda *a, **k: said.append(a))
    monkeypatch.setattr(driver, "popup", lambda m: said.append(m))
    monkeypatch.setattr(driver, "battery_badge", lambda level: None)
    s = _session_with(tuning.Config())
    s.battery, s.charge, s.warned, s.kind, s.many, s.player_no = 43, 2, 100, "wireless", False, 1
    s.battery_now(0, 174)
    assert s.battery == 43 and said == []  # doubted
    s.battery_now(43, 2)
    assert s.battery == 43 and said == []  # it was a glitch
    s.battery_now(0, 2)
    s.battery_now(0, 2)  # said twice: believed
    assert s.battery == 0 and said
