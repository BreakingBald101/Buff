"""Is a newer Buff out? One small question to GitHub, at most once a day.

It asks GitHub's public API for the latest release of Buff and sends nothing about
you or your computer beyond what any web request carries. Turn it off in the app
(Help and reports → "Check for new versions"), or with BUFF_NO_UPDATE_CHECK=1.
"""

from __future__ import annotations

import json
import os
import time
import urllib.request
from pathlib import Path

from buff import __version__

REPO = "BreakingBald101/Buff"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
PAGE = f"https://github.com/{REPO}/releases/latest"
CACHE = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "buff" / "update.json"
OFF = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "buff" / "no-update-check"
DAY = 24 * 3600


def _key(version: str) -> tuple[int, ...]:
    parts = []
    for bit in version.lstrip("v").split("."):
        digits = "".join(ch for ch in bit if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def newer(latest: str, current: str = __version__) -> bool:
    return _key(latest) > _key(current)


def enabled() -> bool:
    return not OFF.exists() and os.environ.get("BUFF_NO_UPDATE_CHECK") != "1"


def set_enabled(on: bool) -> None:
    if on:
        OFF.unlink(missing_ok=True)
    else:
        OFF.parent.mkdir(parents=True, exist_ok=True)
        OFF.write_text("Delete this file to let Buff check for new versions again.\n")


def latest(fetch=None, now: float | None = None) -> str | None:
    """The newest release's version if it's newer than this one, else None."""
    if not enabled():
        return None
    now = time.time() if now is None else now
    try:
        cached = json.loads(CACHE.read_text())
        # (a check "in the future" means the clock was wrong then, or is now: check again)
        if 0 <= now - cached["checked"] < DAY:
            tag = cached.get("tag")
            return tag if isinstance(tag, str) and newer(tag) else None
    except (OSError, ValueError, KeyError, TypeError):
        pass
    tag = None
    try:
        tag = (fetch or _fetch)()
    except Exception:  # noqa: BLE001 - offline, private repo, rate limit: just try tomorrow
        tag = None
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps({"checked": now, "tag": tag}))
    except OSError:
        pass
    return tag if tag and newer(tag) else None


FUNDING = f"https://raw.githubusercontent.com/{REPO}/main/.github/FUNDING.yml"
SPONSOR_CACHE = CACHE.with_name("sponsor.json")


def sponsor_page(fetch=None, now: float | None = None) -> str | None:
    """The GitHub Sponsors page, once the project has turned sponsorship on (by adding
    .github/FUNDING.yml); None until then. Checked at most once a day, with the same off
    switch as the version check."""
    if not enabled():
        return None
    now = time.time() if now is None else now
    try:
        cached = json.loads(SPONSOR_CACHE.read_text())
        if 0 <= now - cached["checked"] < DAY:  # (as in latest: a wrong clock checks again)
            page = cached.get("page")
            return page if isinstance(page, str) else None
    except (OSError, ValueError, KeyError, TypeError):
        pass
    page = None
    try:
        text = (fetch or _fetch_funding)()
        for line in (text or "").splitlines():
            key, _, value = line.partition(":")
            name = value.split("#")[0].strip().strip("[]'\" ")
            if key.strip() == "github" and name:
                page = f"https://github.com/sponsors/{name.split(',')[0].strip()}"
                break
    except Exception:  # noqa: BLE001 - offline or not set up yet
        page = None
    try:
        SPONSOR_CACHE.parent.mkdir(parents=True, exist_ok=True)
        SPONSOR_CACHE.write_text(json.dumps({"checked": now, "page": page}))
    except OSError:
        pass
    return page


def _fetch_funding() -> str | None:
    req = urllib.request.Request(FUNDING, headers={"User-Agent": f"Buff/{__version__}"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.read(4096).decode(errors="replace")


def _fetch() -> str | None:
    req = urllib.request.Request(API, headers={"Accept": "application/vnd.github+json",
                                               "User-Agent": f"Buff/{__version__}"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.load(r).get("tag_name")
