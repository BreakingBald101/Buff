"""Keep personal paths and physical controller addresses out of distributed code."""

import re
from pathlib import Path


def test_portable_sources():
    root = Path(__file__).resolve().parents[1]
    sources = list(root.glob("*.sh"))
    for folder in ("buff", "tools", "tests", "scripts", "packaging"):
        sources.extend(p for p in (root / folder).rglob("*")
                       if p.is_file() and p.suffix in (".py", ".sh", ".spec", ""))
    # Reserve a synthetic, locally administered prefix for controller fixtures.
    address = re.compile(r"(?i)\b(?!02:00:00:00:)(?:[a-f0-9]{2}:){5}[a-f0-9]{2}\b")
    home = re.compile(r"/(?:home|Users)/[a-zA-Z0-9_.-]+/")
    for path in sources:
        source = path.read_text(encoding="utf-8")
        assert not address.search(source), f"Use a synthetic address in {path.name}"
        assert not home.search(source), f"Resolve home paths at runtime in {path.name}"
