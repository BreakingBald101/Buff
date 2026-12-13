"""Starting, stopping and restarting Buff's background programs, for the app and the tray.

Buff runs as three pieces:
- the driver (systemd user service "buff"): the controller itself;
- the tray program (buff.tray): the icon in the panel;
- the overlay (buff.overlay): the quick menu and pop-ups, started and stopped by the tray.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

SERVICE = "buff"
TRAY = r"python[0-9.]* -m buff\.tray"
OVERLAY = r"python[0-9.]* -m buff\.overlay"


def _run(*args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(args, capture_output=True, text=True, check=False, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as e:
        return subprocess.CompletedProcess(args, 1, "", str(e))


def driver_running() -> bool:
    return _run("systemctl", "--user", "is-active", SERVICE).stdout.strip() == "active"


def _pids(pattern: str) -> list[int]:
    out = _run("pgrep", "-f", pattern).stdout
    return [int(x) for x in out.split() if x.isdigit() and int(x) != os.getpid()]


def tray_running() -> bool:
    return bool(_pids(TRAY))


def tray_command() -> list[str]:
    found = shutil.which("buff-tray")
    if found:
        return [found]
    return [sys.executable, "-m", "buff.tray"]


def start_tray(delay: float = 0.0) -> None:
    """Start the tray program on its own, so it outlives whoever started it."""
    env = os.environ.copy()
    env.setdefault("PYTHONPATH", str(Path(__file__).resolve().parent.parent))
    command = tray_command()
    if delay:
        command = ["sh", "-c", f"sleep {delay}; exec \"$@\"", "sh", *command]
    subprocess.Popen(command, env=env, start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def stop_tray(wait: float = 3.0) -> None:
    """Ask the tray (and any overlay, even one left behind) to quit."""
    for pattern in (TRAY, OVERLAY):
        for pid in _pids(pattern):
            try:
                os.kill(pid, 15)
            except OSError:
                pass
    end = time.monotonic() + wait
    while time.monotonic() < end and (_pids(TRAY) or _pids(OVERLAY)):
        time.sleep(0.1)


def start_all() -> None:
    _run("systemctl", "--user", "start", SERVICE)
    if not tray_running():
        start_tray()


def stop_driver() -> None:
    _run("systemctl", "--user", "stop", SERVICE)


def restart_all() -> None:
    _run("systemctl", "--user", "restart", SERVICE)
    stop_tray()
    start_tray()


def quit_all() -> None:
    stop_driver()
    stop_tray()
