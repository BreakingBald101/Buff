"""Per-game profiles: a full set of settings for one Steam game, used while it runs.

A profile is a settings file like config.toml, kept in ~/.config/buff/profiles/ and
named after the game's Steam app id (1091500.toml is Cyberpunk 2077). Its first line
records the game's name. While a game with a profile is running, the driver uses that
file; otherwise it uses config.toml, the default for every game.

Steam starts every game through a launcher whose command line carries
"SteamLaunch AppId=<id>", Proton games and native ones alike, which is how the
running game is spotted.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from buff import tuning
from buff.mapping import CONFIG_DIR

PROFILES_DIR = CONFIG_DIR / "profiles"
NAME_LINE = "# Buff profile for: "

STEAM_ROOTS = [Path.home() / ".local/share/Steam", Path.home() / ".steam/steam",
               Path.home() / ".var/app/com.valvesoftware.Steam/.local/share/Steam"]

# Steam's own tools show up as "games" in the library; nobody wants a profile for them.
NOT_GAMES = re.compile(r"^(Proton|Steam Linux Runtime|Steamworks Common|SteamVR)", re.I)


def path_for(appid: str, folder: Path = PROFILES_DIR) -> Path:
    return folder / f"{appid}.toml"


def profiles(folder: Path = PROFILES_DIR) -> dict[str, str]:
    """Existing profiles: Steam app id -> game name."""
    out = {}
    for p in sorted(folder.glob("*.toml")) if folder.is_dir() else []:
        if not p.stem.isdigit():
            continue
        try:
            first = p.read_text().split("\n", 1)[0]
        except OSError:
            continue
        out[p.stem] = first[len(NAME_LINE):].strip() if first.startswith(NAME_LINE) else f"App {p.stem}"
    return out


def save(c: tuning.Config, appid: str, name: str, folder: Path = PROFILES_DIR) -> Path:
    path = path_for(appid, folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    tuning.save(c, path)
    path.write_text(f"{NAME_LINE}{name}\n" + path.read_text())
    return path


def delete(appid: str, folder: Path = PROFILES_DIR) -> None:
    path_for(appid, folder).unlink(missing_ok=True)


def running_appid(proc: Path = Path("/proc")) -> str | None:
    """The Steam app id of the game running now, or None."""
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            cmd = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        if b"SteamLaunch" not in cmd:
            continue
        m = re.search(rb"AppId=(\d+)", cmd)
        if m and m.group(1) != b"0":
            return m.group(1).decode()
    return None


def _libraries(roots: list[Path]) -> list[Path]:
    libs: list[Path] = []
    for root in roots:
        vdf = root / "steamapps/libraryfolders.vdf"
        try:
            text = vdf.read_text(errors="replace")
        except OSError:
            continue
        libs.append(root)
        for p in re.findall(r'"path"\s+"([^"]+)"', text):
            libs.append(Path(p.replace("\\\\", "\\")))
    seen, out = set(), []
    for lib in libs:
        key = os.path.realpath(lib)
        if key not in seen:
            seen.add(key)
            out.append(lib)
    return out


def steam_games(roots: list[Path] | None = None) -> dict[str, str]:
    """Installed Steam games: app id -> name, sorted by name."""
    games = {}
    for lib in _libraries(roots or STEAM_ROOTS):
        for acf in (lib / "steamapps").glob("appmanifest_*.acf"):
            try:
                text = acf.read_text(errors="replace")
            except OSError:
                continue
            appid = re.search(r'"appid"\s+"(\d+)"', text)
            name = re.search(r'"name"\s+"([^"]+)"', text)
            if appid and name and not NOT_GAMES.match(name.group(1)):
                games[appid.group(1)] = name.group(1)
    return dict(sorted(games.items(), key=lambda kv: kv[1].lower()))


def active(appid: str | None, folder: Path = PROFILES_DIR,
           default: Path = tuning.CONFIG_PATH) -> Path:
    """The settings file to use while this game runs (or none does)."""
    if appid:
        p = path_for(appid, folder)
        if p.exists():
            return p
    return default
