from pathlib import Path

from buff import diagnose


def test_reports_leave_out_the_home_folder_and_user(monkeypatch):
    monkeypatch.setenv("USER", "alexsmith")
    monkeypatch.setattr(Path, "home", staticmethod(lambda: Path("/home/alexsmith")))
    text = f'File "{Path.home()}/Buff/buff/driver.py", line 3 (user alexsmith)'
    out = diagnose.scrub(text)
    assert "alexsmith" not in out and out.startswith('File "~/Buff')


def test_reports_redact_device_addresses():
    assert diagnose.scrub("pad-02:00:00:00:AB:cd") == "pad-<device>"
