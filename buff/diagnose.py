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
import time

from buff import device, hiddesc, status

SAMPLE_SECONDS = 0.6


def _run(*cmd: str) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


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
    return _run("git", "-C", here, "describe", "--always", "--dirty") or "installed copy"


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
             f"- Driver: {_run('systemctl', '--user', 'is-active', 'buff') or 'unknown'}", ""]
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
    log = _run("journalctl", "--user", "-u", "buff", "-n", "25", "--no-pager", "-o", "cat")
    lines += ["", "### Driver log (last 25 lines)", "```", log or "(none)", "```"]
    return "\n".join(lines)


if __name__ == "__main__":
    print(report())
