"""Firmware and Linux doing things Buff wasn't written for (each found by a stress test)."""
import json
import time

from buff import capture, device, hiddesc, sdnotify, status, updates

GAMEPAD = bytes([0x05, 0x01, 0x09, 0x05, 0xA1, 0x01])  # Generic Desktop, Game Pad, Application


def test_a_damaged_description_with_billions_of_controls_is_passed_over_at_once():
    """A Report Count of 4 billion used to build 4 billion entries: Buff froze and ran out
    of memory."""
    desc = GAMEPAD + bytes([0x09, 0x30, 0x75, 0x08, 0x97, 0xFF, 0xFF, 0xFF, 0xFF, 0x81, 0x02, 0xC0])
    t = time.monotonic()
    assert hiddesc.parse(desc) == {}
    assert time.monotonic() - t < 1


def test_a_report_number_past_255_is_passed_over():
    """Report numbers are one byte; a bigger one meant a controller that 'connected' but
    whose buttons never did anything."""
    desc = GAMEPAD + bytes([0x87, 0x00, 0x01, 0x00, 0x00, 0x09, 0x30, 0x75, 0x08, 0x95, 0x01, 0x81, 0x02, 0xC0])
    assert hiddesc.parse(desc) == {}


def test_a_zero_bit_control_is_left_out():
    """Reading a 0-bit control crashed every message ("negative shift count")."""
    desc = GAMEPAD + bytes([0x85, 0x06, 0x09, 0x30, 0x75, 0x00, 0x95, 0x01, 0x81, 0x02,
                            0x09, 0x31, 0x75, 0x08, 0x95, 0x01, 0x81, 0x02, 0xC0])
    rep = hiddesc.parse(desc)[6]
    assert [f.usage for f in rep.fields] == [0x31]


def test_a_long_item_cut_short_ends_the_description():
    assert hiddesc.parse(bytes([0xFE])) == {}


def test_a_controller_name_that_is_not_utf8(tmp_path):
    """A name with odd bytes stopped Buff finding any controller at all."""
    (tmp_path / "device").mkdir()
    (tmp_path / "device" / "uevent").write_bytes(
        b"HID_ID=0003:00001B1C:00003A08\nHID_NAME=SCUF \xff\xfe\n")
    assert device._ids(str(tmp_path)) == (0x1B1C, 0x3A08)
    assert device._name(str(tmp_path)).startswith("SCUF ")


def test_input_device_files_that_are_not_utf8(tmp_path):
    ev = tmp_path / "event3" / "device" / "id"
    ev.mkdir(parents=True)
    (ev / "vendor").write_bytes(b"\xff\xfe")
    (ev / "product").write_bytes(b"3a08")
    assert device.private_gamepad(str(tmp_path)) is False


def test_update_check_after_the_clock_was_ahead(tmp_path, monkeypatch):
    """A check saved while the clock was wrong (ahead) stopped all checks until the real
    time caught up, which could be years."""
    monkeypatch.setattr(updates, "CACHE", tmp_path / "update.json")
    monkeypatch.setattr(updates, "enabled", lambda: True)
    (tmp_path / "update.json").write_text(json.dumps({"checked": 4_000_000_000, "tag": None}))
    fetched = []
    updates.latest(fetch=lambda: fetched.append(1) or None, now=1_800_000_000)
    assert fetched


def test_update_cache_with_a_nonsense_tag(tmp_path, monkeypatch):
    monkeypatch.setattr(updates, "CACHE", tmp_path / "update.json")
    monkeypatch.setattr(updates, "enabled", lambda: True)
    (tmp_path / "update.json").write_text(json.dumps({"checked": 1_800_000_000, "tag": {"x": 1}}))
    assert updates.latest(fetch=lambda: None, now=1_800_000_060) is None


def test_a_damaged_settings_choice_file(tmp_path):
    """A choice file that isn't UTF-8 stopped the driver starting at all."""
    path = tmp_path / "choice"
    path.write_bytes(b"\xff\xfe\n\xff")
    assert status.choice(path) == status.AUTO
    assert status.choice_game(path) is None


def test_clearing_the_status_note_on_a_read_only_disk(tmp_path):
    folder = tmp_path / "ro"
    folder.mkdir()
    (folder / "status.json").write_text("{}")
    folder.chmod(0o500)
    try:
        status.clear(folder / "status.json")  # mustn't raise as the driver stops
    finally:
        folder.chmod(0o700)


def test_systemd_socket_gone(monkeypatch, tmp_path):
    """Telling systemd 'ready' crashed the starting driver when its socket was gone."""
    monkeypatch.setenv("NOTIFY_SOCKET", str(tmp_path / "gone.sock"))
    assert sdnotify.notify("READY=1") is False


def test_a_recording_stops_if_the_clock_moves_back(tmp_path, monkeypatch):
    monkeypatch.setattr(capture, "START_PATH", str(tmp_path / "start"))
    monkeypatch.setattr(capture, "RECORD_PATH", str(tmp_path / "rec"))
    c = capture.Capture()
    (tmp_path / "start").write_text("1030")
    c.check(now_wall=1000)
    assert c.active
    c.check(now_wall=1000 - 3600)  # the clock went back an hour
    assert not c.active
