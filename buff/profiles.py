"""Per-game profiles: a full set of settings for one game, used while it runs.

A profile is a settings file like config.toml, kept in ~/.config/buff/profiles/ and
named after the game's Steam app id (1091500.toml is Cyberpunk 2077). Its first line
records the game's name. While a game with a profile is running, the driver uses that
file; otherwise it uses config.toml, the default for every game.

Steam starts every game through a launcher whose command line carries
"SteamLaunch AppId=<id>", Proton games and native ones alike, which is how the
running game is spotted.

Any other program (a game from Heroic or Lutris, an emulator) gets a profile named
"app-<program>.toml", after the program's file name as it runs (for Windows games under
Wine, the .exe's name). It's in use while a program of that name runs.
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


APP = "app-"


def is_id(text: str) -> bool:
    """A profile id: a Steam app id, or "app-" and a program name."""
    return text.isdigit() or (text.startswith(APP) and bool(re.fullmatch(r"[a-z0-9._+-]+", text[4:])))


def app_id(program: str) -> str:
    """The profile id for a program, from its file name."""
    name = re.split(r"[\\/]", program.strip())[-1].lower()
    return APP + re.sub(r"[^a-z0-9._+-]", "_", name)[:60]


def profiles(folder: Path = PROFILES_DIR) -> dict[str, str]:
    """Existing profiles: id (Steam app id or "app-<program>") -> game name."""
    out = {}
    for p in sorted(folder.glob("*.toml")) if folder.is_dir() else []:
        if not is_id(p.stem):
            continue
        try:  # (a file saved in another encoding mustn't stop the driver)
            first = p.read_text(encoding="utf-8", errors="replace").split("\n", 1)[0]
        except OSError:
            continue
        out[p.stem] = first[len(NAME_LINE):].strip() if first.startswith(NAME_LINE) else f"App {p.stem}"
    return out


def save(c: tuning.Config, appid: str, name: str, folder: Path = PROFILES_DIR) -> Path:
    path = path_for(appid, folder)
    name = " ".join(str(name).split())  # one line: a line break would end the comment
    tuning.write_file(path, f"{NAME_LINE}{name}\n" + tuning.render(c))
    return path


def delete(appid: str, folder: Path = PROFILES_DIR) -> None:
    path_for(appid, folder).unlink(missing_ok=True)


def _programs(proc: Path = Path("/proc")):
    """(pid folder, command line) for every process of this user."""
    me = os.getuid()
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if entry.stat().st_uid != me:
                continue
            cmd = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        if cmd:
            yield entry, cmd


WINE = re.compile(r"^wine(64)?(-preloader)?$")


def program_name(entry: Path, cmd: bytes) -> str:
    """The program's file name: for Windows games under Wine or Proton, the .exe's name;
    otherwise the file the process was started from."""
    first = cmd.split(b"\0", 1)[0].decode(errors="replace")
    last = re.split(r"[\\/]", first)[-1]
    if last.lower().endswith(".exe"):
        return last
    try:
        exe = os.path.basename(os.readlink(entry / "exe"))
    except OSError:
        exe = ""
    if exe and not WINE.match(exe):
        return exe.removesuffix(" (deleted)")
    return last if " " not in last and len(last) < 64 else ""


def running_appid(proc: Path = Path("/proc"), folder: Path = PROFILES_DIR) -> str | None:
    """The game running now: its Steam app id, or the id of a program that has a
    profile ("app-..."); None if neither."""
    wanted = {k for k in profiles(folder) if k.startswith(APP)}
    found_app = None
    for _entry, cmd in _programs(proc):
        if b"SteamLaunch" in cmd:
            m = re.search(rb"AppId=(\d+)", cmd)
            if m and m.group(1) != b"0":
                return m.group(1).decode()
        if wanted and found_app is None:
            name = program_name(_entry, cmd)
            pid = app_id(name) if name else None
            if pid in wanted:
                found_app = pid
    return found_app


# Programs that are never the game: the desktop, browsers, chat, Steam itself, Buff.
NOT_PROGRAMS = re.compile(
    r"^(systemd|dbus|pipewire|wireplumber|pulseaudio|xwayland|xorg|kwin.*|plasma.*|gnome.*|"
    r"mutter|kded.*|ksmserver|baloo.*|akonadi.*|xdg-.*|at-spi.*|gvfs.*|tracker.*|evolution.*|"
    r"firefox|chrome|chromium|brave|vivaldi|opera|thunderbird|discord|vesktop|slack|"
    r"telegram.*|signal.*|code|codium|electron|steam|steamwebhelper|steam-runtime.*|"
    r"reaper|pressure-vessel.*|srt-bwrap|bwrap|wine(server|64|-preloader)?|wineserver|"
    r"explorer\.exe|services\.exe|winedevice\.exe|plugplay\.exe|svchost\.exe|"
    r"rpcss\.exe|conhost\.exe|start\.exe|tabtip\.exe|steam\.exe|"
    r"sh|bash|zsh|fish|python3?|python3\.\d+|node|java|sudo|ssh.*|gpg-agent|"
    r"konsole|kitty|alacritty|gnome-terminal.*|ptyxis|dolphin|nautilus|krunner|"
    r"heroic|lutris|bottles|gamescope|gamemoded|mangohud|obs|claude|buff.*)$", re.I)


def running_programs(proc: Path = Path("/proc")) -> dict[str, str]:
    """Programs that might be a game, for picking one: id -> its file name. Windows
    programs (.exe) and anything using a lot of memory come first."""
    seen: dict[str, tuple[int, str]] = {}
    for entry, cmd in _programs(proc):
        name = program_name(entry, cmd)
        if not name or NOT_PROGRAMS.match(name) or name.startswith(("[", "-")) \
                or re.fullmatch(r"[\d.]+", name):
            continue
        try:
            rss = int((entry / "statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")
        except (OSError, ValueError, IndexError):
            rss = 0
        exe = name.lower().endswith(".exe")
        if not exe and rss < 150 * 1024 * 1024:
            continue
        score = rss + (1 << 40 if exe else 0)
        key = app_id(name)
        if key not in seen or seen[key][0] < score:
            seen[key] = (score, name)
    return {k: v[1] for k, v in sorted(seen.items(), key=lambda kv: -kv[1][0])}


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
