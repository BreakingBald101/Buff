"""What the driver knows right now, shared with the app and the tray icon.

The driver is the only thing that talks to the controller. It writes a small JSON note to
$XDG_RUNTIME_DIR/buff-status.json whenever something changes (battery, charging,
connection, which profile is in use), and the app and tray read it. The note disappears
with the login session, and it's deleted when the driver stops.

It also carries requests the other way: $XDG_RUNTIME_DIR/buff-choice holds a profile the
person picked by hand (from the tray or the controller), which overrides spotting the game.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from pathlib import Path


def _runtime() -> Path:
    """The login session's private folder. Without one (never the case under systemd), a
    folder of Buff's own in /tmp, made private, and only if it's ours: another account
    could have made that name first to read or plant Buff's files."""
    given = os.environ.get("XDG_RUNTIME_DIR")
    if given:
        return Path(given)
    folder = Path(f"/tmp/buff-{os.getuid()}")
    try:
        folder.mkdir(mode=0o700, exist_ok=True)
        st = folder.lstat()
        if st.st_uid != os.getuid() or not folder.is_dir() or folder.is_symlink():
            raise OSError(f"{folder} belongs to someone else")
        os.chmod(folder, 0o700)
    except OSError:
        import tempfile
        folder = Path(tempfile.mkdtemp(prefix="buff-"))
    return folder


RUNTIME = _runtime()
STATUS_PATH = RUNTIME / "buff-status.json"
CHOICE_PATH = RUNTIME / "buff-choice"
FIND_PATH = RUNTIME / "buff-find"  # the app asks the driver to buzz and flash the controllers
POWER_OFF_PATH = RUNTIME / "buff-power-off"  # the app asks the driver to switch the controllers off
DESKTOP_ASK_PATH = RUNTIME / "buff-desktop-ask"  # the menu, app or tray asks to switch desktop mode


def ask_desktop() -> None:
    """Ask the driver to switch desktop mode on or off for player 1."""
    try:
        DESKTOP_ASK_PATH.touch()
    except OSError:
        pass

AUTO = "auto"  # no choice: follow the running game
DEFAULT = "default"  # the all-games settings, even while a profiled game runs

# Charging state, property 0x10 (Corsair's convention).
CHARGING, ON_BATTERY, FULL = 1, 2, 3


def write(data: dict, path: Path = STATUS_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    os.replace(tmp, path)  # readers never see half a file


def read(path: Path = STATUS_PATH) -> dict:
    """The driver's note; {} if there's none, or it's damaged."""
    from buff.files import read_json
    return read_json(path)


def clear(path: Path = STATUS_PATH) -> None:
    path.unlink(missing_ok=True)


def _choice_lines(path: Path) -> list[str]:
    try:
        return path.read_text().split("\n")
    except OSError:
        return []


def choice(path: Path = CHOICE_PATH) -> str:
    """AUTO, DEFAULT, or a profile's Steam app id."""
    lines = _choice_lines(path)
    value = (lines[0].strip() if lines else "") or AUTO
    # only the choices there are: a damaged or hand-made file mustn't name a path
    # ("../../somewhere") that the driver would then read settings from
    from buff.profiles import is_id
    return value if value in (AUTO, DEFAULT) or is_id(value) else AUTO


def choice_game(path: Path = CHOICE_PATH) -> str | None:
    """The game that was running when the choice was made: the choice lasts until it closes.
    None: made with no game running, so it stays until changed."""
    lines = _choice_lines(path)
    return lines[1].strip() or None if len(lines) > 1 else None


def choose(value: str, path: Path = CHOICE_PATH, game: str | None = "running") -> None:
    """Pick the settings to use. Picked during a game, it ends when that game closes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if value == AUTO:
        path.unlink(missing_ok=True)
        return
    if game == "running":
        game = read(path.parent / STATUS_PATH.name).get("game") or None
    path.write_text(value + ("\n" + str(game) if game else ""))


def notify(title: str, body: str, urgent: bool = False, wait: bool = False) -> None:
    """A desktop notification, if the desktop offers them. Never raises, and never holds
    up the caller (the driver's controller loop): a slow or missing notification service
    can take seconds to answer. `wait` sends it before returning, for short-lived
    programs."""
    if wait:
        _notify(title, body, urgent)
    else:
        threading.Thread(target=_notify, args=(title, body, urgent), daemon=True).start()


def _notify(title: str, body: str, urgent: bool) -> None:
    try:
        if shutil.which("notify-send"):
            subprocess.run(["notify-send", "--app-name=Buff", "--icon=buff",
                            f"--urgency={'critical' if urgent else 'normal'}", title, body],
                           timeout=5, check=False, capture_output=True)
        elif shutil.which("gdbus"):
            subprocess.run(["gdbus", "call", "--session", "--dest=org.freedesktop.Notifications",
                            "--object-path=/org/freedesktop/Notifications",
                            "--method=org.freedesktop.Notifications.Notify", "Buff", "0",
                            "input-gaming", title, body, "[]", "{}", "8000"],
                           timeout=5, check=False, capture_output=True)
    except (OSError, subprocess.SubprocessError):
        pass


def battery_warning(level: int, charging: bool, warned: int | None) -> tuple[str | None, int | None]:
    """Whether to warn now: returns (message or None, the new 'already warned at' mark).
    Warns once at 15% and again at 5%; charging resets it."""
    if charging:
        return None, None
    for mark in (5, 15):
        if level <= mark and (warned is None or warned > mark):
            return (f"Controller battery at {level}%. "
                    + ("Plug it in now." if mark == 5 else "Time to charge it soon.")), mark
    return None, warned
