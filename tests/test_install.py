"""install.sh, run for real in a throwaway home folder: systemctl and sudo are stand-ins,
so nothing outside the test's own folder is touched."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(shutil.which("bash") is None or shutil.which("python3") is None,
                                reason="needs bash and python3")


def _source(tmp: Path, version: str) -> Path:
    """A copy of Buff that says it's `version`."""
    src = tmp / f"src-{version}"
    shutil.copytree(ROOT / "buff", src / "buff", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "udev", src / "udev")
    shutil.copy(ROOT / "install.sh", src / "install.sh")
    init = src / "buff" / "__init__.py"
    init.write_text(re.sub(r'__version__ = "[^"]*"', f'__version__ = "{version}"', init.read_text()))
    return src


def _install(tmp: Path, version: str) -> subprocess.CompletedProcess:
    fake = tmp / "fake-bin"
    fake.mkdir(exist_ok=True)
    (fake / "systemctl").write_text("#!/bin/sh\necho \"$@\" >> \"$HOME/systemctl.log\"\nexit 0\n")
    (fake / "sudo").write_text("#!/bin/sh\necho \"sudo $*\" >> \"$HOME/sudo.log\"\nexit 99\n")
    for f in fake.iterdir():
        f.chmod(0o755)
    home = tmp / "home"
    home.mkdir(exist_ok=True)
    env = {"PATH": f"{fake}:{os.environ['PATH']}", "HOME": str(home),
           "XDG_DATA_HOME": str(home / ".local/share"), "XDG_CONFIG_HOME": str(home / ".config"),
           "XDG_CURRENT_DESKTOP": "KDE"}
    return subprocess.run(["bash", str(_source(tmp, version) / "install.sh"), "--update"],
                          env=env, capture_output=True, text=True, timeout=120)


def test_going_back_to_an_older_version_keeps_it(tmp_path):
    """Installing an older version over a newer one (going back after a bad update) used
    to delete the very folder just installed, so the driver couldn't start."""
    versions = tmp_path / "home/.local/share/buff/versions"
    for v in ("0.13.4", "0.13.3", "0.13.2"):
        r = _install(tmp_path, v)
        assert r.returncode == 0, r.stdout + r.stderr
        assert os.readlink(versions / "current") == v
        assert (versions / v / "buff" / "driver.py").exists()
    kept = sorted(p.name for p in versions.iterdir() if p.name != "current")
    assert kept == ["0.13.2", "0.13.4"]  # the one installed, and the newest to go back to
    unit = (tmp_path / "home/.config/systemd/user/buff.service").read_text()
    path = re.search(r"PYTHONPATH=([^\"\n]+)", unit).group(1)
    assert Path(path, "buff", "driver.py").exists()  # the service runs files that exist
    assert not (tmp_path / "home/sudo.log").exists()  # an update never asks for a password


def test_updates_keep_two_versions(tmp_path):
    versions = tmp_path / "home/.local/share/buff/versions"
    for v in ("1.0.0", "1.1.0", "1.2.0", "1.10.0"):
        assert _install(tmp_path, v).returncode == 0
    assert sorted(p.name for p in versions.iterdir() if p.name != "current") == ["1.10.0", "1.2.0"]


def test_a_home_folder_with_a_space_still_works(tmp_path):
    """systemd units and menu entries split an unquoted "/home/Jo Smith/..." in two."""
    spaced = tmp_path / "Jo Smith"
    spaced.mkdir()
    r = _install(spaced, "1.0.0")
    assert r.returncode == 0, r.stdout + r.stderr
    home = spaced / "home"
    unit = (home / ".config/systemd/user/buff.service").read_text()
    assert 'Environment="PYTHONPATH=' in unit and 'ExecStart="' in unit
    for desktop in (home / ".local/share/applications/buff.desktop",
                    home / ".config/autostart/buff-tray.desktop"):
        if desktop.exists():
            exec_line = next(l for l in desktop.read_text().splitlines() if l.startswith("Exec="))
            assert exec_line.startswith('Exec="') and exec_line.endswith('"')
    if shutil.which("systemd-analyze"):
        units = home / ".config/systemd/user"
        out = subprocess.run(["systemd-analyze", "--user", "verify", str(units / "buff.service"),
                              str(units / "buff-update.service")],
                             capture_output=True, text=True, timeout=60)
        bad = [l for l in out.stderr.splitlines() if "buff" in l and "Unit buff" not in l
               and ("Neither a valid executable" in l or "not absolute" in l or "Invalid" in l)]
        assert not bad, out.stderr
