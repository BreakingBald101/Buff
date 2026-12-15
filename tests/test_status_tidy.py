"""status.read() tidies the driver's note, so a damaged one can't break the app or tray."""
import json

from buff import status

REAL = {  # what the driver writes (see driver.main), two controllers
    "connected": True, "connection": "wireless", "battery": 80, "charging": 2,
    "controllers": [
        {"player": 1, "name": "SCUF Envision Pro V2", "firmware": "0.28.133", "ids": "1b1c:3a08",
         "layout": "known", "connection": "wireless", "battery": 80, "charging": 2,
         "hours_left": 6.5, "power": ["draining", "On battery."],
         "signal": {"bars": 4, "words": "Strong", "ms": 3, "missed": 0, "of": 10},
         "dropouts": 0, "sleep": "unknown"},
        {"player": 2, "name": "SCUF Envision Pro V2", "firmware": None, "ids": "1b1c:3a05",
         "layout": "known", "connection": "wired", "battery": None, "charging": None,
         "hours_left": None, "power": None, "signal": None, "dropouts": 0, "sleep": 15},
    ],
    "unrecognised": [{"name": "Pad", "ids": "1234:5678", "how": "guess", "reason": "new"}],
    "profile": None, "profile_name": "All games (default)", "choice": "auto", "game": None,
    "version": "0.13.7", "playing": False, "desktop": False, "light": "#4fc3f7",
}


def test_a_real_note_comes_through_unchanged(tmp_path):
    path = tmp_path / "status.json"
    path.write_text(json.dumps(REAL))
    assert status.read(path) == REAL


def test_a_newer_drivers_extra_fields_are_kept():
    assert status.tidy({"connected": True, "something_new": [1]})["something_new"] == [1]


def test_damaged_parts_are_left_out():
    note = status.tidy({
        "connected": "yes", "battery": True, "controllers": [
            "junk", {"player": "one", "battery": float("nan"), "power": [1, 2],
                     "signal": {"bars": 2, "words": "Fair"}, "connection": "wireless"}],
        "unrecognised": None})
    assert "connected" not in note and "battery" not in note
    assert note["controllers"] == [{"player": 1, "connection": "wireless", "signal": None}]
    assert note["unrecognised"] == []


def test_not_a_note_at_all():
    for junk in (None, [], "x", 7):
        assert status.tidy(junk) == {}


def test_waiting_to_find_and_last_seen(monkeypatch):
    import time
    from buff import status, ui
    status.wait_to_find(60)
    assert status.waiting_until() > time.time()
    status.stop_waiting()
    assert status.waiting_until() is None
    status.FIND_WAIT_PATH.write_text(f"{time.time() - 1:.0f}")
    assert status.waiting_until() is None  # an old wait is over
    status.wait_to_find(60, ["045e:0b13"])
    assert status.wanted_now("045e:0b13") and not status.wanted_now("1b1c:3a08")
    status.wait_to_find(60)  # (knowing none: whichever comes on)
    assert status.waiting_for() == [] and status.wanted_now("1b1c:3a08")
    status.FIND_WAIT_PATH.write_text(f"{time.time() + 60:.0f}")  # an older app's wait
    assert status.wanted_now("1b1c:3a08")
    status.FIND_WAIT_PATH.unlink()
    status.ask_find()
    assert status.FIND_PATH.read_text() == "all"
    status.FIND_PATH.unlink()

    now = time.time()
    status.note_last_seen("045e:0b13", {"name": "Xbox controller", "battery": 7})
    status.note_last_seen("1b1c:3a08", {"name": "SCUF", "battery": None})
    seen = status.last_seen()
    seen["1b1c:3a08"]["at"] = now - 25 * 60
    lines = ui.last_seen_lines(seen, on_ids=set(), now=now)
    assert lines[0].startswith("Xbox controller: last on just now, battery 7%. It was nearly flat")
    assert lines[1] == "SCUF: last on 25 minutes ago."
    assert ui.last_seen_lines(seen, on_ids={"045e:0b13"}, now=now) == [lines[1]]  # on: not listed
    status.forget_last_seen("045e:0b13")
    assert list(status.last_seen()) == ["1b1c:3a08"]
    assert ui.seen_ago(now - 3 * 86400, now).startswith("on ")
