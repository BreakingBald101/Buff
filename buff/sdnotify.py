"""Talking to systemd: 'ready', and keeping the virtual pad alive across driver restarts.

A virtual device exists as long as its /dev/uinput file stays open. systemd can hold
that file for the service while it restarts (its "file descriptor store") and hand it
back to the new process, so games never see the pad disappear and reappear (which
leaves Steam holding a stuck "ghost" controller). On a real stop, systemd closes it and
the pad goes away as it should.
"""

from __future__ import annotations

import array
import os
import socket

LISTEN_FDS_START = 3


def _socket_address() -> str | None:
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return None
    return "\0" + addr[1:] if addr.startswith("@") else addr


def notify(message: str, fds: list[int] | None = None) -> bool:
    """Send a message to systemd (if running under it). True if sent."""
    addr = _socket_address()
    if addr is None:
        return False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            ancillary = []
            if fds:
                ancillary = [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", fds))]
            s.sendmsg([message.encode()], ancillary, 0, addr)
    except OSError:  # systemd's socket gone or busy, no files left: as if not under systemd
        return False
    return True


def store_fd(fd: int, name: str) -> bool:
    return notify(f"FDSTORE=1\nFDNAME={name}", [fd])


def remove_fd(name: str) -> bool:
    return notify(f"FDSTOREREMOVE=1\nFDNAME={name}")


_handed: dict[str, int] | None = None


def stored_fds() -> dict[str, int]:
    """File descriptors systemd handed back to this process, by name (safe to ask twice)."""
    global _handed
    if _handed is None:
        _handed = _read_handed()
    return dict(_handed)


def _read_handed() -> dict[str, int]:
    try:
        if int(os.environ.get("LISTEN_PID", "0")) != os.getpid():
            return {}
        count = int(os.environ.get("LISTEN_FDS", "0"))
    except ValueError:
        return {}
    names = os.environ.get("LISTEN_FDNAMES", "").split(":")
    out = {}
    for i in range(count):
        name = names[i] if i < len(names) and names[i] else f"fd{i}"
        out[name] = LISTEN_FDS_START + i
    for var in ("LISTEN_PID", "LISTEN_FDS", "LISTEN_FDNAMES"):
        os.environ.pop(var, None)
    return out
