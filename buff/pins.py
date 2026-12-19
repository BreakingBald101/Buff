"""Settings for one controller: a profile pinned to a model or to one physical SCUF.

Normally every controller uses the settings of the game that's running. A pin keeps one
on a profile of its own (a friend's controller, a kid's), whatever game runs. A pin can
name a model (vendor:product) or one physical controller (model@key, matched locally by a
keyed hash of its serial, so no serial is ever written down).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

CHOICES = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "buff" / "controllers.json"


def local_path() -> Path:
    """Where pins to one physical controller are kept (beside CHOICES)."""
    return CHOICES.with_name("local-pins.json")


def ident(vendor: int, product: int) -> str:
    return f"{vendor:04x}:{product:04x}"


def _read(path: str) -> str:
    try:
        return Path(path).read_text(errors="replace").strip()
    except OSError:
        return ""


def instance_key(model: str, identifier: str | None, folder: Path | None = None) -> str | None:
    """Match a controller locally. Never write a hardware serial or radio address."""
    import hashlib
    import secrets
    raw = (identifier or "").strip().lower()
    digits = re.sub(r"[^a-z0-9]", "", raw)
    if len(digits) < 4 or len(set(digits)) < 2 or digits in ("unknown", "none", "123456", "12345678"):
        return None
    path = (folder or CHOICES.parent) / "device-key"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(secrets.token_bytes(32))
        except FileExistsError:
            pass
        key = path.read_bytes()
        if len(key) == 32:
            return model + "@" + hashlib.blake2s(raw.encode(), key=key, digest_size=16).hexdigest()
    except OSError:
        pass
    return None


def controller_key(node: str, model: str) -> str | None:
    """The local key for the SCUF behind this hidraw node (from its serial), if it has one."""
    name = Path(node).name
    fields = _read(f"/sys/class/hidraw/{name}/device/uevent").splitlines()
    unique = next((line[9:] for line in fields if line.startswith("HID_UNIQ=")), "")
    if not unique:
        unique = _read(f"/sys/class/hidraw/{name}/device/../../serial")
    return instance_key(model, unique)


def controller_pin(model: str, instance: str | None) -> str | None:
    """The profile pinned to this controller: its own pin first, else its model's."""
    if instance and instance.startswith(model + "@"):
        preferred = pins(local_path()).get(instance)
        if preferred:
            return None if preferred == "auto" else preferred
    return pins().get(model)


def pins(path: Path | None = None) -> dict[str, str]:
    """Controllers given their own settings: ids -> a profile's id, used whatever game runs,
    while the others follow the game."""
    from buff.files import read_json
    raw = read_json(path or CHOICES).get("pins")
    return {k: v for k, v in raw.items() if isinstance(v, str)} if isinstance(raw, dict) else {}


def pin(ids: str, profile: str | None, path: Path | None = None) -> None:
    """Give a controller its own settings; None: follow the game. Anything else the file
    holds (an older Buff's choices for other makes) is kept as it is."""
    import json
    from buff.files import read_json
    path = path or CHOICES
    data = read_json(path)
    now = pins(path)
    if profile:
        now[ids] = profile
    else:
        now.pop(ids, None)
    data["pins"] = now
    from buff.tuning import write_file
    write_file(path, json.dumps(data, indent=1))
