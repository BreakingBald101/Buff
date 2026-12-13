"""The rule that keeps the controller's own gamepad away from Steam and games."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from buff import device

ROOT = Path(__file__).resolve().parent.parent
RULE = ROOT / "udev" / "71-buff-hide.rules"


def test_rule_runs_between_access_given_and_applied():
    # udev runs rule files in name order: 70-uaccess adds access, 73-seat-late applies it.
    assert sorted(["70-uaccess.rules", RULE.name, "71-seat.rules", "73-seat-late.rules"]).index(
        RULE.name) in (1, 2)
    assert "70-uaccess.rules" < RULE.name < "73-seat-late.rules"


def test_rule_only_takes_access_from_the_v2_gamepad():
    lines = [line for line in RULE.read_text().splitlines() if line and not line.startswith("#")]
    assert len(lines) == 1
    rule = lines[0]
    assert 'TAG-="uaccess"' in rule
    assert 'ENV{ID_INPUT_JOYSTICK}=="1"' in rule
    assert 'ATTRS{idVendor}=="1b1c"' in rule and "3a08" in rule
    assert "hidraw" not in rule  # Buff's own channel stays readable


@pytest.mark.skipif(not shutil.which("udevadm"), reason="needs udevadm")
def test_rules_parse():
    r = subprocess.run(["udevadm", "verify", str(RULE), str(ROOT / "udev" / "70-buff.rules")],
                       capture_output=True, text=True)
    if "Unknown command" in r.stderr or "unrecognized" in r.stderr.lower():
        pytest.skip("udevadm too old to verify")
    assert r.returncode == 0, r.stdout + r.stderr


def test_installers_ship_both_rules():
    for f in ["install.sh", "packaging/files/install-files.sh", "packaging/fedora/buff.spec"]:
        assert "71-buff-hide.rules" in (ROOT / f).read_text() or "RULES=" in (ROOT / f).read_text(), f
    assert "71-buff-hide.rules" in (ROOT / "uninstall.sh").read_text()


def _fake(tmp_path, name, vendor, product, js=True):
    d = tmp_path / name / "device"
    (d / "id").mkdir(parents=True)
    (d / "id" / "vendor").write_text(vendor + "\n")
    (d / "id" / "product").write_text(product + "\n")
    if js:
        (d / "js1").mkdir()


def test_private_gamepad_spots_a_hidden_v2(tmp_path, monkeypatch):
    _fake(tmp_path, "event30", "1b1c", "3a08")
    _fake(tmp_path, "event29", "1b1c", "3a08", js=False)
    _fake(tmp_path, "event5", "046d", "c52b")
    monkeypatch.setattr(os, "access", lambda p, mode: not p.endswith("event30"))
    assert device.private_gamepad(str(tmp_path))
    monkeypatch.setattr(os, "access", lambda p, mode: True)
    assert not device.private_gamepad(str(tmp_path))


def test_stopped_driver_wording_matches_the_hide_rule(tmp_path):
    """With the hide rule, stopping the driver leaves games with no controller at all:
    the app and tray must say so, not "games see the controller as Linux does"."""
    from buff import device
    assert not device.hide_rule_installed((str(tmp_path),))
    assert "as Linux does" in device.stopped_effect(False)
    (tmp_path / device.HIDE_RULE).write_text("")
    assert device.hide_rule_installed((str(tmp_path),))
    assert "don't see the controller" in device.stopped_effect(True)
