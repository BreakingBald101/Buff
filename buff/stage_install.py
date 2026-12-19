"""Stage a complete Linux install before publishing the version and current link."""

import ctypes
import os
from pathlib import Path
import shutil
import sys
import tempfile


def exchange(left: Path, right: Path) -> None:
    # Linux renameat2(RENAME_EXCHANGE) swaps even non-empty directories in one step.
    libc = ctypes.CDLL(None, use_errno=True)
    at_fdcwd, rename_exchange = -100, 2
    if libc.renameat2(at_fdcwd, os.fsencode(left), at_fdcwd, os.fsencode(right), rename_exchange):
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), right)


def publish(src: Path, versions: Path, version: str) -> None:
    versions.mkdir(parents=True, exist_ok=True)
    dest = versions / version
    with tempfile.TemporaryDirectory(dir=versions) as tmp:
        stage = Path(tmp) / "new"
        shutil.copytree(src, stage / "buff", ignore=shutil.ignore_patterns("__pycache__"))
        for path in (stage / "buff").glob("*.py"):
            compile(path.read_bytes(), str(path), "exec")
        for required in ("__init__.py", "driver.py", "ui.py", "icon.svg"):
            if not (stage / "buff" / required).is_file():
                raise ValueError(f"Missing Buff file: {required}")
        link = Path(tmp) / "current"
        link.symlink_to(version)
        replacing = dest.exists()
        if replacing:
            exchange(stage, dest)
        else:
            stage.rename(dest)
        try:
            link.replace(versions / "current")
        except OSError:
            if replacing:
                exchange(stage, dest)
            raise


if __name__ == "__main__":
    publish(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
