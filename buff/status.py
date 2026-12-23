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
FIX_SOUND_PATH = RUNTIME / "buff-fix-sound"  # the menu asks the driver to put the headset's sound right
DESKTOP_ASK_PATH = RUNTIME / "buff-desktop-ask"  # the menu, app or tray asks to switch desktop mode


STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "buff"
FIND_WAIT_PATH = RUNTIME / "buff-find-wait"  # buzz the next controller switched on, until then
LAST_SEEN_PATH = STATE / "last-seen.json"  # each controller's last moments on (for finding it)
NEARLY_EMPTY = 10  # battery % at which a controller that went off is probably flat


def ask_find(others: bool = False) -> None:
    """Ask the driver to buzz and flash the controllers that are on (others: all but the
    one whose Quick Menu is open, the one in someone's hand)."""
    try:
        FIND_PATH.write_text("others" if others else "all")
    except OSError:
        pass


def ask_fix_sound() -> None:
    """Ask the driver to put the headset's sound and mic right (it says how it went)."""
    try:
        FIX_SOUND_PATH.touch()
    except OSError:
        pass


def wait_to_find(seconds: float = 3600, ids: list[str] | None = None) -> None:
    """Buzz and flash a lost controller the moment it's switched on, for the next
    `seconds`: one that's off can't be reached. ids: the lost ones ("vvvv:pppp"; none:
    whichever comes on first). Others switched on meanwhile are left alone."""
    import time
    try:
        FIND_WAIT_PATH.write_text(json.dumps({"until": round(time.time() + seconds),
                                              "ids": list(ids or [])}))
    except OSError:
        pass


def _wait() -> tuple[float, list[str]] | None:
    import time
    try:
        data = json.loads(FIND_WAIT_PATH.read_text())
    except (OSError, ValueError):
        return None
    if isinstance(data, (int, float)):  # (written before it named the controller)
        data = {"until": data}
    if isinstance(data, dict) and "found" in data:  # over: it was found
        return None
    if not isinstance(data, dict) or not isinstance(data.get("until"), (int, float)):
        return None
    if data["until"] <= time.time():
        return None
    ids = data.get("ids")
    return float(data["until"]), [i for i in ids if isinstance(i, str)] if isinstance(ids, list) else []


def waiting_for() -> list[str] | None:
    """The controllers being waited for ([]: any), or None if not waiting."""
    w = _wait()
    return None if w is None else w[1]


def wanted_now(ids: str, instance: str | None = None) -> bool:
    """Whether this controller, just switched on, is the one being looked for (by its
    model, or by its own key)."""
    w = waiting_for()
    return w is not None and (not w or ids in w or instance in w)


def stop_waiting() -> None:
    FIND_WAIT_PATH.unlink(missing_ok=True)


def found_it(name: str) -> None:
    """The driver: the controller looked for came on (and is buzzing). The wait is over;
    the app says which, and when."""
    import time
    try:
        FIND_WAIT_PATH.write_text(json.dumps({"found": name, "at": round(time.time())}))
    except OSError:
        pass


def found() -> tuple[str, float] | None:
    """(name, when) of the controller found in the last 10 minutes, if one was."""
    import time
    try:
        data = json.loads(FIND_WAIT_PATH.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("found"), str) \
            or not isinstance(data.get("at"), (int, float)) or time.time() - data["at"] > 600:
        return None
    return data["found"], float(data["at"])


def waiting_until() -> float | None:
    """When waiting to find a controller ends (None: not waiting, or it's over)."""
    w = _wait()
    return None if w is None else w[0]


def last_seen() -> dict[str, dict]:
    """ids, or a controller's own key -> {"name", "at" (seconds since 1970), "battery" (% or
    None), "connection", "player"}."""
    try:
        data = json.loads(LAST_SEEN_PATH.read_text())
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def note_last_seen(ids: str, entry: dict) -> None:
    """Remember a controller's last moments on (the driver, when it goes)."""
    import time
    seen = last_seen()
    seen.pop(ids.split("@")[0], None)  # (from before its own key was known)
    seen[ids] = {"at": round(time.time()), **entry}
    try:
        LAST_SEEN_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = LAST_SEEN_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(seen, indent=1))
        tmp.replace(LAST_SEEN_PATH)
    except OSError:
        pass


def forget_last_seen(ids: str) -> None:
    seen = last_seen()
    if seen.pop(ids, None) is not None:
        try:
            LAST_SEEN_PATH.write_text(json.dumps(seen, indent=1))
        except OSError:
            pass


def assignment_path(player):
    return RUNTIME / f"buff-assign-{player}"


def ask_assignment(controllers, source, target):
    """Include both live bindings so a delayed request cannot swap a replacement pad."""
    from buff import tuning
    bindings = {c["player"]: c.get("binding") for c in controllers}
    if not bindings.get(source) or source == target:
        return False
    try:
        tuning.write_file(assignment_path(source), json.dumps(
            [target, bindings[source], bindings.get(target)]))
        return True
    except OSError:
        return False


def take_assignment(source):
    path = assignment_path(source)
    pending = path.with_suffix(".pending")
    try:
        path.replace(pending)
    except FileNotFoundError:
        return None
    try:
        data = json.loads(pending.read_text())
        if isinstance(data, list) and len(data) == 3 and type(data[0]) is int:
            return data
    except (OSError, ValueError):
        pass
    finally:
        pending.unlink(missing_ok=True)
    return None


def desktop_request(player):
    return DESKTOP_ASK_PATH.with_name(f"buff-desktop-ask-{player}")


def ask_desktop(player=None) -> None:
    """Ask the driver to switch a player's desktop mode on or off. No player given: off for
    whoever has it on, else on for the lowest-numbered player."""
    on = [c["player"] for c in read().get("controllers") or [] if c.get("desktop")]
    try:
        for path in ([desktop_request(player)] if player else
                     [desktop_request(n) for n in on] or [DESKTOP_ASK_PATH]):
            path.touch()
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
    """The driver's note; {} if there's none, or it's damaged. A field of the wrong kind
    (a damaged file, or one from a much older or newer driver) is left out, so the app,
    tray and overlay only ever see what they expect, or nothing."""
    from buff.files import read_json
    return tidy(read_json(path))


_NUM, _TEXT, _FLAG = (int, float), (str,), (bool,)
_PLAYER = {"node": _TEXT, "light": _TEXT, "instance": _TEXT, "binding": _TEXT, "player": (int,), "desktop": _FLAG, "name": _TEXT, "firmware": _TEXT, "ids": _TEXT, "layout": _TEXT,
           "connection": _TEXT, "battery": _NUM, "charging": (int,), "hours_left": _NUM,
           "power": (list,), "signal": (dict,), "dropouts": (int,), "sleep": _TEXT + _NUM, "can": (dict,)}
_NOTE = {"connected": _FLAG, "connection": _TEXT, "battery": _NUM, "charging": (int,),
         "controllers": (list,), "unrecognised": (list,), "profile": _TEXT,
         "profile_name": _TEXT, "choice": _TEXT, "game": _TEXT + (int,), "version": _TEXT,
         "ptt": _FLAG, "playing": _FLAG, "desktop": _FLAG, "light": _TEXT, "power": (list,),
         "hours_left": _NUM}
_SIGNAL = {"bars": (int,), "words": _TEXT, "ms": _NUM, "missed": (int,), "of": (int,)}
_STRANGER = {"name": _TEXT, "ids": _TEXT, "how": _TEXT, "reason": _TEXT}


def _fits(value, kinds) -> bool:
    if isinstance(value, bool) and bool not in kinds:
        return False  # (True is an int to Python, but not a battery level)
    if isinstance(value, float) and value != value:
        return False  # NaN
    return isinstance(value, kinds)


def _keep(d: dict, schema: dict) -> dict:
    """d's known fields that have the right kind; others pass through only if unknown
    (a newer driver's extras), and None always passes (it means 'not known')."""
    return {k: v for k, v in d.items() if v is None or k not in schema or _fits(v, schema[k])}


def _good_power(d: dict) -> dict:
    """'power' is [state, sentence]: anything else is left out."""
    power = d.get("power")
    if power is not None and not (len(power) >= 2 and all(isinstance(x, str) for x in power[:2])):
        del d["power"]
    return d


def tidy(note) -> dict:
    if not isinstance(note, dict):
        return {}
    note = _good_power(_keep(note, _NOTE))
    players = []
    for c in note.get("controllers") or []:
        if not isinstance(c, dict):
            continue
        c = _keep(c, _PLAYER)
        c.setdefault("player", len(players) + 1)
        c = _good_power(c)
        can = c.get("can")
        if can is not None and not (isinstance(can.get("buttons"), list)
                                    and isinstance(can.get("features"), list)):
            del c["can"]
        if isinstance(c.get("signal"), dict):
            sig = _keep(c["signal"], _SIGNAL)  # all of it or none of it ('ms' may be None)
            whole = all(sig.get(k) is not None for k in ("bars", "words", "missed", "of"))
            c["signal"] = sig if whole and "ms" in sig else None
        players.append(c)
    if "controllers" in note:
        note["controllers"] = players
    if "unrecognised" in note:
        note["unrecognised"] = [_keep(m, _STRANGER) | {"name": m["name"]}
                                for m in note["unrecognised"] or []
                                if isinstance(m, dict) and isinstance(m.get("name"), str)]
    return note


def clear(path: Path = STATUS_PATH) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:  # (a read-only or broken disk: the stopping driver mustn't fail on it)
        pass


def _choice_lines(path: Path) -> list[str]:
    try:
        return path.read_text().split("\n")
    except (OSError, ValueError):  # (ValueError: a damaged file, not UTF-8)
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
        return
    try:
        threading.Thread(target=_notify, args=(title, body, urgent), daemon=True).start()
    except RuntimeError:  # no threads left (the system is struggling): skip it
        pass


def _notify(title: str, body: str, urgent: bool) -> None:
    try:
        if shutil.which("notify-send"):
            # (never "critical": the desktop keeps those up until clicked, and someone
            # in a game can't, without reaching for the mouse)
            subprocess.run(["notify-send", "--app-name=Buff", "--icon=buff", "--urgency=normal",
                            "--expire-time=8000", title, body],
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
