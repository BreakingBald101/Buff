"""The `buff` command: open the app, or a few things for scripts and keyboard shortcuts.

  buff                  open the app
  buff status           what the driver is doing now
  buff profile          which settings are in use, and the choices
  buff profile auto     follow the running game (the usual)
  buff profile default  the all-games settings
  buff profile next / prev / <name or id>

Profile choices are the same as the tray menu's and Player + G1/G2/G3.
"""

from __future__ import annotations

import sys

from buff import __version__, profiles, status

HELP = __doc__.split("\n\n", 1)[1].split("\n\n")[0]


def describe(choice: str, names: dict[str, str]) -> str:
    if choice == status.AUTO:
        return "auto (follows the running game)"
    if choice == status.DEFAULT:
        return "all games (default)"
    return names.get(choice, choice)


def cmd_status() -> int:
    note = status.read()
    if not note:
        print("The driver isn't running (start it with: systemctl --user start buff).")
        return 1
    print(f"Buff {note.get('version', __version__)}")
    players = note.get("controllers") or []
    if not players:
        print("  no controller connected")
    for i, pl in enumerate(players, 1):
        bits = [pl.get("connection") or ""]
        if pl.get("battery") is not None:
            charging = {status.CHARGING: ", charging", status.FULL: ", charged"}.get(pl.get("charging"), "")
            bits.append(f"battery {pl['battery']}%{charging}")
        print(f"  controller {i}: " + ", ".join(b for b in bits if b))
    if note.get("desktop"):
        print("  desktop mode is on")
    names = profiles.profiles()
    print("Settings in use: " + (note.get("profile_name") or "All games (default)"))
    print("Choice: " + describe(status.choice(), names))
    return 0


def cmd_profile(args: list[str]) -> int:
    names = profiles.profiles()
    if not args:
        print("Choice: " + describe(status.choice(), names))
        print("Profiles: " + (", ".join(f"{n} ({k})" for k, n in names.items()) or "none yet"))
        return 0
    want = " ".join(args)
    if want in ("auto", "default"):
        status.choose(status.AUTO if want == "auto" else status.DEFAULT)
    elif want in ("next", "prev"):
        order = [status.DEFAULT, *names]
        current = status.choice()
        if current not in order:
            active = status.read().get("profile")
            current = active if active in order else status.DEFAULT
        status.choose(order[(order.index(current) + (1 if want == "next" else -1)) % len(order)])
    else:
        hits = [k for k, n in names.items() if want == k or want.lower() in n.lower()]
        if len(hits) != 1:
            print(("No profile matches " if not hits else "More than one profile matches ")
                  + repr(want) + ". Profiles: " + (", ".join(names.values()) or "none yet"))
            return 1
        status.choose(hits[0])
    print("Now: " + describe(status.choice(), names))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] in ("-h", "--help", "help"):
        print(HELP)
        return 0
    if args and args[0] in ("-V", "--version", "version"):
        print(f"Buff {__version__}")
        return 0
    if args and args[0] == "status":
        return cmd_status()
    if args and args[0] == "profile":
        return cmd_profile(args[1:])
    if args:
        print(f"Unknown command {args[0]!r}.\n\n{HELP}", file=sys.stderr)
        return 2
    from buff import ui  # needs PySide6; the commands above don't
    return ui.main()


if __name__ == "__main__":
    sys.exit(main())
