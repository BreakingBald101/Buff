from pathlib import Path

from buff import diagnose


def test_reports_leave_out_the_home_folder_and_user(monkeypatch):
    monkeypatch.setenv("USER", "alexsmith")
    monkeypatch.setattr(Path, "home", staticmethod(lambda: Path("/home/alexsmith")))
    text = 'File "/home/alexsmith/Buff/buff/driver.py", line 3 (user alexsmith)'
    out = diagnose.scrub(text)
    assert "alexsmith" not in out and out.startswith('File "~/Buff')
