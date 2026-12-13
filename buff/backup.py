"""Back up all of Buff's settings to one file, and restore them (on a new computer, or
after a reinstall).

The file is a zip holding the settings, game profiles, macros (they're in the settings),
learned button layouts and the app's look. Restoring keeps a copy of what was there
first, next to the settings, so a restore can be undone.
"""

from __future__ import annotations

import re
import time
import zipfile
from pathlib import Path

from buff import tuning

CONFIG_DIR = tuning.CONFIG_PATH.parent
# What belongs in a backup: a name pattern each file must match, nothing else
KEEP = re.compile(r"^(config\.toml|appearance\.json|map\.json|layouts/[\w.-]+\.json"
                  r"|profiles/[\w.-]+\.toml)$")
MARK = "buff-backup.txt"


def files(folder: Path = CONFIG_DIR) -> list[str]:
    """The settings files there are, as names inside the backup."""
    out = []
    for path in sorted(folder.rglob("*")):
        name = path.relative_to(folder).as_posix()
        if path.is_file() and KEEP.match(name):
            out.append(name)
    return out


def save(target: Path, folder: Path = CONFIG_DIR) -> int:
    """Write a backup; returns how many files went in."""
    names = files(folder)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(MARK, f"Buff settings backup, {time.strftime('%Y-%m-%d %H:%M')}\n")
        for name in names:
            z.write(folder / name, name)
    return len(names)


def check(source: Path) -> list[str]:
    """The settings files in a backup. Raises ValueError if it isn't a Buff backup."""
    try:
        with zipfile.ZipFile(source) as z:
            names = z.namelist()
            if MARK not in names:
                raise ValueError("this isn't a Buff backup")
            return [n for n in names if KEEP.match(n)]
    except zipfile.BadZipFile:
        raise ValueError("this isn't a Buff backup") from None


def restore(source: Path, folder: Path = CONFIG_DIR) -> tuple[int, Path | None]:
    """Put a backup's files in place, first saving what's there now. Only files whose names
    match KEEP are written, so a backup can't put anything anywhere else. Returns how many
    files were restored and where the copy of the old settings went."""
    names = check(source)
    before = None
    if files(folder):
        before = folder / f"before-restore-{time.strftime('%Y%m%d-%H%M%S')}.zip"
        save(before, folder)
    with zipfile.ZipFile(source) as z:
        for name in names:
            # in one step each: the running driver never reads a half-written file
            tuning.write_file(folder / name, z.read(name).decode("utf-8", errors="replace"))
    return len(names), before
