from buff.mapping import STEPS, InputState, Reader, Session, load, save, to_map

# The receiver's real ranges: sticks on X/Y and Z/RZ, triggers on RX/RY.
RANGES = {0: (-32768, 32767), 1: (-32768, 32767), 2: (-32768, 32767),
          3: (0, 1023), 4: (0, 1023), 5: (-32768, 32767), 16: (-1, 1), 17: (-1, 1)}
KEY, ABS = 1, 3


def test_button_press_is_a_hit_release_is_not():
    st = InputState(RANGES)
    assert st.feed(KEY, 304, 1) == ("key", 304)
    assert not st.released()
    assert st.feed(KEY, 304, 0) is None
    assert st.released()


def test_small_stick_drift_is_ignored_and_a_full_push_counts_once():
    st = InputState(RANGES)
    assert st.feed(ABS, 0, 5000) is None
    assert st.feed(ABS, 0, -30000) == ("axis", 0, -1)
    assert st.feed(ABS, 0, -32000) is None  # still held: not a second hit
    st.feed(ABS, 0, 100)
    assert st.released()


def test_trigger_counts_from_its_resting_end():
    st = InputState(RANGES)
    assert st.feed(ABS, 3, 400) is None
    assert st.feed(ABS, 3, 900) == ("axis", 3, 1)
    assert st.share(3) > 0.85


def test_dpad_hat_hits_once_per_press():
    st = InputState(RANGES)
    assert st.feed(ABS, 17, -1) == ("hat", 17, -1)
    assert not st.released()
    st.feed(ABS, 17, 0)
    assert st.released()


def test_session_refuses_duplicates_and_wrong_kinds():
    s = Session()
    assert s.offer(("key", 304)) == ("ok", "A")
    assert s.offer(("key", 304)) == ("taken", "A")
    assert s.offer(("axis", 0, 1)) == ("wrong", "button")
    assert s.step.id == "B"


def full_session():
    s = Session()
    hits = iter([("key", 304 + i) for i in range(6)])
    for step in STEPS:
        if step.kind == "trigger":
            s.offer(("axis", 3 if step.id == "LT" else 4, 1))
        elif step.kind == "stick":
            code = {"LX": 0, "LY": 1, "RX": 2, "RY": 5}[step.id[:2]]
            s.offer(("axis", code, 1 if step.id.endswith("+") else -1))
        elif step.id.startswith("D"):
            axis, sign = {"DUP": (17, -1), "DDOWN": (17, 1), "DLEFT": (16, -1),
                          "DRIGHT": (16, 1)}[step.id]
            s.offer(("hat", axis, sign))
        elif step.id in ("VIEW", "MENU", "HOME", "LS", "RS"):
            s.offer(("key", {"VIEW": 314, "MENU": 315, "HOME": 316, "LS": 317, "RS": 318}[step.id]))
        else:
            assert s.offer(next(hits))[0] == "ok"
    assert s.in_extras
    assert s.offer(("key", 704)) == ("ok", "P1")
    assert s.offer(("key", 704)) == ("taken", "P1")
    return s


def test_whole_run_saves_and_reads_back(tmp_path):
    data = to_map(full_session(), {"name": "test"}, RANGES)
    path = save(data, tmp_path / "map.json")
    back = load(path)
    assert back["controls"]["LT"] == {"type": "axis", "code": 3, "sign": 1, "min": 0, "max": 1023}
    assert back["controls"]["P1"] == {"type": "key", "code": 704}

    r = Reader(back)
    st = InputState(RANGES)
    st.feed(KEY, 704, 1)
    st.feed(ABS, 17, -1)
    assert r.pressed(st) == {"P1", "DUP"}
    st.feed(ABS, 3, 1023)
    assert r.trigger(st, "LT") == 1.0
    st.feed(ABS, 2, -32768)  # right stick fully left
    x, y = r.stick(st, "R")
    assert x == -1.0 and y == 0.0


def test_skip_and_back():
    s = Session()
    s.skip()
    assert s.found["A"] is None and s.step.id == "B"
    s.back()
    assert s.step.id == "A" and "A" not in s.found


def test_recorder_keeps_changes_only_and_counts_private_messages(tmp_path):
    from buff.discover import Recorder
    r = Recorder()
    r.begin("SAX_L")
    r.raw("1.3", bytes([0x06, 1, 2]))
    r.raw("1.3", bytes([0x06, 1, 2]))  # same again: not kept
    r.raw("1.3", bytes([0x58, 9]))
    r.key(304, 1)
    r.key(304, 0)
    assert r.heard["SAX_L"] == {"keys": [304], "private": 1}
    assert len(r.rows) == 4
    lines = r.save(tmp_path).read_text().splitlines()
    assert len(lines) == 4 and '"step": "SAX_L"' in lines[0]
