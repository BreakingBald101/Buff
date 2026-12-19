"""Portable settings and soundboard backups. Restore merges into existing settings."""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
import zipfile
import zlib
from pathlib import Path

from buff import tuning
from buff.micfilter import SOUND_TYPES

CONFIG_DIR = tuning.CONFIG_PATH.parent
KEEP = re.compile(r"config\.toml|(?:appearance|map|controllers)\.json|layouts/[\w.-]+\.json"
                  r"|profiles/[\w.+-]+\.toml")
MARK = "buff-backup.txt"


def _keep(name: str) -> bool:
    if KEEP.fullmatch(name):
        return True
    return (name.startswith("sounds/") and name.count("/") == 1
            and Path(name).suffix.lower() in SOUND_TYPES)


def files(folder: Path = CONFIG_DIR) -> list[str]:
    """The settings files there are, as names inside the backup."""
    return [p.relative_to(folder).as_posix() for p in sorted(folder.rglob("*"))
            if p.is_file() and _keep(p.relative_to(folder).as_posix())]


def save(target: Path, folder: Path = CONFIG_DIR) -> int:
    """Finish the archive before replacing any existing backup."""
    names = files(folder)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        staged = Path(tmp) / "backup.zip"
        with zipfile.ZipFile(staged, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(MARK, f"Buff settings backup, {time.strftime('%Y-%m-%d %H:%M')}\n")
            for name in names:
                if name == "controllers.json":
                    data = json.loads((folder / name).read_text())
                    if "powera_bluetooth" in data:
                        del data["powera_bluetooth"]
                        z.writestr(name, json.dumps(data))
                        continue
                z.write(folder / name, name)
        staged.chmod(0o600)
        staged.replace(target)
    return len(names)


def check(source: Path) -> list[str]:
    """The settings files in a backup. Raises ValueError if it isn't a Buff backup."""
    try:
        with zipfile.ZipFile(source) as z:
            if MARK not in z.namelist():
                raise ValueError("this isn't a Buff backup")
            names = [n for n in z.namelist() if _keep(n)]
            if len(set(names)) != len(names):
                raise ValueError("duplicate entries in backup")
            return names
    except zipfile.BadZipFile as e:
        raise ValueError("this isn't a Buff backup") from e


def _stage(source: Path, names: list[str], stage: Path) -> None:
    try:
        with zipfile.ZipFile(source) as z:
            for name in names:
                path = stage / name
                path.parent.mkdir(exist_ok=True)
                with z.open(name) as src, path.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                path.chmod(0o600)
                if name.endswith(".toml"):
                    tuning.tomllib.loads(path.read_text(encoding="utf-8"))
                elif name.endswith(".json"):
                    json.loads(path.read_text(encoding="utf-8"))
    except (zipfile.BadZipFile, RuntimeError, EOFError, zlib.error, ValueError) as e:
        raise ValueError(f"Couldn't read the backup: {e}") from e


def restore(source: Path, folder: Path = CONFIG_DIR, *,
            remove: tuple[str, ...] = ()) -> tuple[int, Path | None]:
    """Validate every member before publishing. Roll back completed writes on error."""
    names = check(source)
    folder.mkdir(parents=True, exist_ok=True)
    before = None
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        stage = Path(tmp)
        _stage(source, names, stage)
        if "controllers.json" in names:
            from buff.files import read_json
            path = stage / "controllers.json"
            data = json.loads(path.read_text())
            if not isinstance(data, dict):
                raise ValueError("Invalid controller settings")
            local = read_json(folder / "controllers.json")
            if "powera_bluetooth" in data or "powera_bluetooth" in local:
                data.pop("powera_bluetooth", None)
                if "powera_bluetooth" in local:
                    data["powera_bluetooth"] = local["powera_bluetooth"]
                tuning.write_file(path, json.dumps(data))
        existing = set(files(folder))
        # Only remove files explicitly selected from the local settings inventory.
        extras = sorted((existing & set(remove)) - set(names)) if names else []
        if existing and names:
            before = folder / f"before-restore-{time.time_ns()}.zip"
            save(before, folder)
        old = stage / "old"
        for name in names + extras:
            dest = folder / name
            dest.parent.mkdir(exist_ok=True)
            if dest.exists():
                (old / name).parent.mkdir(parents=True, exist_ok=True)
                os.link(dest, old / name)
        done = []
        try:
            for name in names:
                (stage / name).replace(folder / name)
                done.append(name)
            for name in extras:
                (folder / name).unlink()
                done.append(name)
        except OSError:
            for name in reversed(done):
                if (old / name).exists():
                    (old / name).replace(folder / name)
                else:
                    (folder / name).unlink(missing_ok=True)
            raise
    return len(names), before
