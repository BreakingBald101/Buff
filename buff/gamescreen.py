"""Which monitor the game is on, so the overlays show over it rather than wherever the
mouse pointer happens to be.

On KDE, Buff asks KWin with a tiny KWin script, loaded for a moment and removed again: it
reports the monitor of the game's window (Steam names them steam_app_<number>), or failing
that a full-screen window, or failing that the focused window. The answer comes back over
D-Bus to this process. Elsewhere, or if KWin doesn't answer, it's None and the overlays
go where the desktop puts them (the monitor it calls active).
"""

from __future__ import annotations

import os
import tempfile
import time

from PySide6.QtCore import QCoreApplication, QEventLoop, QObject, Slot
from PySide6.QtGui import QGuiApplication, QScreen

SERVICE = "io.github.breakingbald101.Buff.Overlay"
PATH = "/gamescreen"
PLUGIN = "buff-gamescreen"
WAIT = 0.3     # seconds to wait for KWin's answer
KEEP = 2.0     # an answer is reused this long (pop-ups can come in bursts)

SCRIPT = """
var list = workspace.windowList();
var active = workspace.activeWindow;
var game = null, full = null;
for (var i = 0; i < list.length; i++) {
    var w = list[i];
    if (w.minimized) continue;
    if (String(w.resourceClass).indexOf("steam_app_") === 0 && (!game || w === active || w.fullScreen)) game = w;
    if (w.fullScreen && (!full || w === active)) full = w;
}
var pick = game || full || active;
callDBus("%(service)s", "%(path)s", "%(service)s", "found",
         pick ? String(pick.output.name) : "",
         game ? "game" : full ? "full screen" : pick ? "focused" : "none");
"""


def pick_output(names: list[str], answer: str | None) -> str | None:
    """The monitor name to use, if it's one Qt knows."""
    return answer if answer and answer in names else None


class _Receiver(QObject):
    def __init__(self) -> None:
        super().__init__()
        self.answer: tuple[str, str] | None = None

    @Slot(str, str)
    def found(self, output: str, why: str) -> None:
        self.answer = (output, why)


class GameScreen:
    def __init__(self) -> None:
        self.ready = False
        self.cached: tuple[float, str | None] = (0.0, None)
        self.why = ""
        if "KDE" not in os.environ.get("XDG_CURRENT_DESKTOP", "").upper():
            return
        try:
            from PySide6.QtDBus import QDBusConnection, QDBusInterface
        except ImportError:
            return
        self.bus = QDBusConnection.sessionBus()
        self.receiver = _Receiver()
        if not (self.bus.isConnected() and self.bus.registerService(SERVICE)
                and self.bus.registerObject(PATH, SERVICE, self.receiver,
                                            QDBusConnection.RegisterOption.ExportAllSlots)):
            return
        self.Interface = QDBusInterface
        folder = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
        self.script = os.path.join(folder, f"buff-gamescreen-{os.getuid()}.js")
        try:
            with open(self.script, "w") as f:
                f.write(SCRIPT % {"service": SERVICE, "path": PATH})
        except OSError:
            return
        self.ready = True

    def output(self) -> str | None:
        """The name of the game's monitor, or None if it can't tell."""
        if not self.ready:
            return None
        now = time.monotonic()
        if now - self.cached[0] < KEEP:
            return self.cached[1]
        self.receiver.answer = None
        scripting = self.Interface("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", self.bus)
        scripting.call("unloadScript", PLUGIN)  # a leftover from a crash
        reply = scripting.call("loadScript", self.script, PLUGIN)
        args = reply.arguments()
        if not args or not isinstance(args[0], int) or args[0] < 0:
            self.cached = (now, None)
            return None
        self.Interface("org.kde.KWin", f"/Scripting/Script{args[0]}", "org.kde.kwin.Script",
                       self.bus).call("run")
        end = time.monotonic() + WAIT
        while self.receiver.answer is None and time.monotonic() < end:
            QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents, 20)
        scripting.call("unloadScript", PLUGIN)
        output, self.why = self.receiver.answer or ("", "")
        names = [s.name() for s in QGuiApplication.screens()]
        self.cached = (now, pick_output(names, output))
        return self.cached[1]

    def screen(self) -> QScreen | None:
        name = self.output()
        return next((s for s in QGuiApplication.screens() if s.name() == name), None)


_ONE: list[GameScreen] = []


def game_screen() -> QScreen | None:
    """The game's monitor; None to let the desktop decide."""
    if not _ONE:
        _ONE.append(GameScreen())
    return _ONE[0].screen()
