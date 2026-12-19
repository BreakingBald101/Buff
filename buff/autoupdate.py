"""Automatic updates, if the person turns them on (Help and reports). Off by default.

Run by a systemd timer (buff-update.timer) about once an hour; it does nothing unless
switched on, and asks GitHub at most once a day. When a newer release is out it:

1. downloads the release's file from GitHub over HTTPS and checks it is a Buff of the
   version GitHub named;
2. installs it beside the current one (install.sh --update: no password, no questions);
3. switches the driver over only when no game is running and the controller has been
   idle for two minutes, so nobody loses their controller mid-game; otherwise the next
   run (or the next login) does it.

Only installs made by install.sh update this way. A git checkout (install.sh --dev) is
updated with git, and a distro package by the package manager. If an update needs a new
permission rule, which needs a password, it says so and leaves that step to the person.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

from buff import __version__, status, updates

ON = updates.OFF.with_name("auto-update")
DATA = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
VERSIONS = DATA / "buff" / "versions"
ALLOWED_HOSTS = ("https://github.com/", "https://objects.githubusercontent.com/",
                 "https://release-assets.githubusercontent.com/")


def installed_here() -> Path | None:
    """The versions folder this copy of Buff runs from, or None for git/package copies."""
    here = Path(__file__).resolve().parent.parent
    return here if here.parent == VERSIONS.resolve() else None


def can_update() -> tuple[bool, str]:
    if installed_here() is None:
        if (Path(__file__).resolve().parent.parent / ".git").exists():
            return False, "This copy of Buff runs from a git folder: update it with git pull."
        return False, ("This copy of Buff came from a package or an older installer: update "
                       "it the same way (or run install.sh once to allow automatic updates).")
    return True, ""


def enabled() -> bool:
    return ON.exists()


def set_enabled(on: bool) -> None:
    if on:
        ON.parent.mkdir(parents=True, exist_ok=True)
        ON.write_text("Buff updates itself while this file exists (Help and reports).\n")
    else:
        ON.unlink(missing_ok=True)


def notify(text: str) -> None:
    try:
        subprocess.run(["notify-send", "-a", "Buff", "-i", "buff", "Buff", text],
                       timeout=5, capture_output=True)
    except (OSError, subprocess.SubprocessError):
        pass
    print(text)


def is_download(name: str) -> bool:
    """A release's Buff download, however its name is spelt (buff-1.0.tar.gz, Buff-1.0.tar.gz)."""
    return name.lower().startswith("buff-") and name.lower().endswith(".tar.gz")


MAX_DOWNLOAD = 20 * 1024 * 1024


def _asset_url(tag: str) -> str:
    req = urllib.request.Request(f"https://api.github.com/repos/{updates.REPO}/releases/tags/{tag}",
                                 headers={"Accept": "application/vnd.github+json",
                                          "User-Agent": f"Buff/{__version__}"})
    with urllib.request.urlopen(req, timeout=10) as r:
        release = json.load(r)
    for a in release.get("assets", []):
        if is_download(a.get("name", "")):
            return a["browser_download_url"]
    raise ValueError(f"release {tag} has no Buff download")


def download(tag: str, into: Path) -> Path:
    """Fetch and unpack the release; returns its folder. Refuses anything odd."""
    url = _asset_url(tag)
    if not url.startswith(ALLOWED_HOSTS):
        raise ValueError(f"unexpected download address {url}")
    archive = into / "buff.tar.gz"
    req = urllib.request.Request(url, headers={"User-Agent": f"Buff/{__version__}"})
    with urllib.request.urlopen(req, timeout=60) as r, open(archive, "wb") as f:
        while chunk := r.read(1 << 16):  # stop as soon as it's too big, not after
            f.write(chunk)
            if f.tell() > MAX_DOWNLOAD:
                raise ValueError("download is far too big for Buff")
    with tarfile.open(archive) as t:
        for m in t.getmembers():
            if m.name.startswith(("/", "..")) or ".." in Path(m.name).parts \
                    or not (m.isfile() or m.isdir()):
                raise ValueError(f"unsafe file in the download: {m.name}")
        t.extractall(into, filter="data") if hasattr(tarfile, "data_filter") else t.extractall(into)
    roots = [p for p in into.iterdir() if p.is_dir()]
    if len(roots) != 1:
        raise ValueError("unexpected layout in the download")
    src = roots[0]
    text = (src / "buff" / "__init__.py").read_text()
    want = tag.lstrip("v")
    if f'__version__ = "{want}"' not in text or not (src / "install.sh").exists():
        raise ValueError(f"the download isn't Buff {want}")
    return src


def idle() -> bool:
    """No game running and the controller untouched for two minutes."""
    from buff import profiles
    note = status.read() or {}
    return profiles.running_appid() is None and not note.get("playing")


def switch_over(target: str) -> bool:
    """Restart the driver and tray on the installed version, if nobody is playing."""
    note = status.read() or {}
    if note.get("version") == target:
        return True
    if not idle():
        return False
    # A restart, not a stop and start: systemd keeps the virtual pad open across it, so
    # even a game Buff can't tell is running (one without a profile, from Heroic or
    # Lutris, left idle for a cutscene) keeps its controller through the update.
    try:
        subprocess.run(["systemctl", "--user", "restart", "buff.service"],
                       capture_output=True, timeout=30, check=True)
    except (OSError, subprocess.SubprocessError) as e:
        notify(f"Buff {target} was installed but the driver restart failed: {e}")
        return False
    for _ in range(50):
        if status.read().get("version") == target:
            break
        time.sleep(0.1)
    else:
        notify(f"Buff {target} was installed but the driver hasn't confirmed the update.")
        return False
    subprocess.run(["pkill", "-f", "python.* -m buff.tray"], capture_output=True)
    tray = Path.home() / ".local" / "bin" / "buff-tray"
    if tray.exists():
        subprocess.Popen([str(tray)], start_new_session=True, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    notify(f"Buff updated to {target}.")
    return True


def current_target() -> str | None:
    link = VERSIONS / "current"
    return link.resolve().name if link.exists() else None


def run() -> int:
    if not enabled():
        return 0
    ok, why = can_update()
    if not ok:
        print(why)
        return 0
    target = current_target()
    running = (status.read() or {}).get("version")
    if target and running and running != target:  # installed earlier, waiting for quiet
        switch_over(target)
        return 0
    tag = updates.latest()
    if not tag:
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        try:
            src = download(tag, Path(tmp))
        except Exception as e:  # noqa: BLE001 - try again on the next run
            print(f"couldn't download Buff {tag}: {e}")
            return 0
        r = subprocess.run(["bash", str(src / "install.sh"), "--update"], capture_output=True,
                           text=True, timeout=300)
        print(r.stdout[-2000:], r.stderr[-2000:])
        if r.returncode != 0:
            notify(f"Buff couldn't update itself to {tag}. Run its installer by hand to see why.")
            return 0
        if "NEEDS-RULE" in r.stdout:
            notify("This Buff update has a new permission rule, which needs your password: run "
                   "the one-line installer again when convenient.")
    switch_over(tag.lstrip("v"))
    return 0


if __name__ == "__main__":
    sys.exit(run())
