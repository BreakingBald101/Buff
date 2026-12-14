"""A report for a bug report or for adding a new model: what Buff sees, nothing personal.

It holds the controller's ids and name, its firmware, its own description of its
messages, a few sample messages, and the driver's recent log. No serial numbers,
computer name or user name.
"""

from __future__ import annotations

import glob
import os
import platform
import select
import subprocess
import sys
import time
import traceback
import zipfile
from pathlib import Path

from buff import __version__, capture, device, hiddesc, status

STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "buff"
CRASH_LOG = STATE / "app-crash.log"
DRIVER_PROBLEMS = STATE / "driver-problems.log"  # errors the driver carried on through
PROBLEMS_MAX = 256 * 1024


def note_problem(where: str, text: str, path: Path | None = None) -> None:
    """Keep the driver's unexpected errors for problem reports: the system log may not
    keep them, and they scroll out of its last lines. Never grows past 256 KB."""
    path = path or DRIVER_PROBLEMS
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > PROBLEMS_MAX:
            keep = path.read_bytes()[-PROBLEMS_MAX // 2:]
            path.write_bytes(keep[keep.find(b"\n--- ") + 1:] if b"\n--- " in keep else b"")
        with open(path, "a", encoding="utf-8", errors="replace") as f:
            f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} Buff {__version__}, {where}\n")
            f.write(text if text.endswith("\n") else text + "\n")
    except OSError:
        pass  # a full disk: the system log still has it
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "buff"


def scrub(text: str) -> str:
    """Take the home folder and user name out of text that goes into a report."""
    home = str(Path.home())
    user = os.environ.get("USER") or os.path.basename(home)
    text = text.replace(home, "~")
    if len(user) >= 3:
        text = text.replace(user, "<user>")
    return text


def install_crash_log() -> None:
    """Keep a note of the app's or tray's crashes, for problem reports."""
    previous = sys.excepthook

    def hook(kind, value, tb):
        try:
            STATE.mkdir(parents=True, exist_ok=True)
            with open(CRASH_LOG, "a") as f:
                f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} Buff {__version__}\n")
                f.write("".join(traceback.format_exception(kind, value, tb)))
        except OSError:
            pass
        previous(kind, value, tb)
    sys.excepthook = hook


SAMPLE_SECONDS = 0.6


def _run(*cmd: str) -> str:
    try:
        from buff.audio import plain_env  # reports read the same in every language
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5, env=plain_env(),
                              errors="replace").stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _other_gamepads() -> list[str]:
    """Other makes' pads Linux sees: what Buff makes of each (its driver decides how the
    buttons come in)."""
    from buff import generic
    try:
        found = generic.find()
    except Exception as e:  # noqa: BLE001 - a report must still come out
        return ["", f"Other gamepads: couldn't look ({e})"]
    out = []
    for m in found:
        driver = generic.driver_of(m.node) or "?"
        how = {"generic": "Buff drives it", "taught": "Buff drives it (taught layout)",
               "ask": "not asked yet", "left": "left as Linux sees it"}.get(m.how, m.how)
        out.append(f"- {m.name} ({m.vendor:04x}:{m.product:04x}), {m.connection}, "
                   f"Linux driver {driver}, {os.path.basename(m.node)}: {how}")
    return ["", "### Other gamepads", *(out or ["- none"])]


def _distro() -> str:
    try:
        for line in open("/etc/os-release"):
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return "unknown"


def _version() -> str:
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    commit = _run("git", "-C", here, "describe", "--always", "--dirty")
    return f"{__version__}" + (f" ({commit})" if commit else "")


def _samples(node: str) -> list[str]:
    """A few distinct messages from the controller (it sends constantly while on)."""
    try:
        fd = os.open(node, os.O_RDONLY | os.O_NONBLOCK)
    except OSError as e:
        return [f"(can't read: {e.strerror})"]
    seen: list[str] = []
    end = time.monotonic() + SAMPLE_SECONDS
    try:
        while time.monotonic() < end and len(seen) < 8:
            if select.select([fd], [], [], 0.05)[0]:
                try:
                    data = os.read(fd, 64).hex()
                except OSError:
                    break
                if data not in seen:
                    seen.append(data)
    finally:
        os.close(fd)
    return seen or ["(nothing arrived: is the controller on?)"]


def report() -> str:
    lines = ["## Buff report", "",
             f"- Buff: {_version()}",
             f"- System: {_distro()}, Linux {platform.release()}, Python {platform.python_version()}",
             f"- Driver: {_run('systemctl', '--user', 'is-active', 'buff') or 'unknown'}"]
    from buff import audio
    missing = audio.missing_tools()
    lines += [f"- Missing sound commands: {', '.join(sorted(missing))}" if missing
              else "- Sound commands: all there", ""]
    note = status.read()
    for c in note.get("controllers") or []:
        lines.append(f"- Player {c.get('player')}: {c.get('name', '?')} ({c.get('ids', '?')}), "
                     f"{c.get('connection')}, firmware {c.get('firmware') or '?'}, "
                     f"layout {c.get('layout', '?')}")
    seen_any = False
    for h in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        ids = device._ids(h)
        if not ids or ids[0] not in device.VENDORS:
            continue
        seen_any = True
        node = "/dev/" + os.path.basename(h)
        try:
            desc = open(os.path.join(h, "device", "report_descriptor"), "rb").read()
        except OSError:
            desc = b""
        m = device.classify(node)
        lines += ["", f"### {device._name(h)} ({ids[0]:04x}:{ids[1]:04x}), {os.path.basename(h)}",
                  f"- Buff's view: {m.how + (': ' + m.reason if m.reason else '') if m else 'not a gamepad channel'}",
                  f"- Description ({len(desc)} bytes): `{desc.hex()}`"]
        rep = hiddesc.gamepad_report(desc)
        if rep:
            fields = ", ".join(f"{f.page:x}/{f.usage:x}@{f.offset}+{f.size}" for f in rep.fields
                               if f.page != hiddesc.BUTTON_PAGE)
            lines.append(f"- Gamepad report {rep.report_id}: {rep.bits} bits; "
                         f"{len(rep.buttons())} buttons; {fields}")
            lines.append("- Sample messages: " + " ".join(f"`{s}`" for s in _samples(node)))
    if not seen_any:
        lines += ["", "No SCUF or Corsair devices found."]
    lines += _other_gamepads()
    log = _run("journalctl", "--user", "-u", "buff", "-n", "60", "--no-pager", "-o", "cat")
    lines += ["", "### Driver log (last 60 lines)", "```", log or "(none)", "```"]
    if CRASH_LOG.exists():
        tail = CRASH_LOG.read_text(errors="replace").splitlines()[-40:]
        lines += ["", "### App crashes (latest)", "```", *tail, "```"]
    if DRIVER_PROBLEMS.exists():
        tail = DRIVER_PROBLEMS.read_text(errors="replace").splitlines()[-60:]
        lines += ["", "### Driver problems it carried on through (latest)", "```", *tail, "```"]
    return scrub("\n".join(lines))


def bundle(folder: Path | None = None) -> Path:
    """One zip with everything a fix might need: the report, the last recording, Buff's
    settings, learned layouts, crash notes and a longer driver log."""
    folder = folder or Path.home()
    path = folder / f"buff-problem-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    def add(name: str, text: str) -> None:
        z.writestr(name, scrub(text))

    def read(f) -> str:
        try:
            return Path(f).read_text(errors="replace")
        except OSError:
            return ""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        add("report.md", report())
        if os.path.exists(capture.RECORD_PATH):
            add("recording.jsonl", read(capture.RECORD_PATH))
        add("driver-log.txt", _run("journalctl", "--user", "-u", "buff", "-n", "400",
                                   "--no-pager", "-o", "cat") or "(none)")
        for f in sorted(CONFIG.glob("*.toml")) + sorted(CONFIG.glob("profiles/*.toml")) \
                + sorted(CONFIG.glob("layouts/*.json")):
            add("settings/" + str(f.relative_to(CONFIG)), read(f))
        if CRASH_LOG.exists():
            add("app-crash.log", read(CRASH_LOG))
        if DRIVER_PROBLEMS.exists():
            add("driver-problems.log", read(DRIVER_PROBLEMS))
        note = status.read()
        if note:
            import json
            add("status.json", json.dumps(note, indent=1))
    return path


if __name__ == "__main__":
    print(report())
