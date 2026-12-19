"""Buff's tray icon: battery at a glance, and quick switches, without opening the app.

Run with:  python3 -m buff.tray   (the installer starts it at login)
The icon is a battery gauge (grey while the controller is off). Hover for details; the
menu picks a profile by hand or lets Buff follow the running game, opens the app, and
pauses or resumes the driver. It only reads the driver's status note and writes the
profile choice: it never talks to the controller itself.
"""

from __future__ import annotations

import os
import subprocess
import sys

from PySide6.QtCore import QTimer
from PySide6.QtGui import QAction, QActionGroup, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from buff import profiles, status
from buff.ui import SERVICE, battery_text, driver_active, players_text, systemctl

GREEN, YELLOW, RED, GREY = "#66bb6a", "#f2c94c", "#eb5757", "#8b949e"


def gauge(level: int | None, charging, connected: bool) -> QIcon:
    """The battery icon; `charging` is a battery state, or True/False from older callers."""
    from buff import battery, batteryicon
    state = charging if isinstance(charging, str) else (battery.CHARGING if charging else battery.DRAINING)
    return QIcon(batteryicon.pixmap(level, state, connected))


class Tray:
    def __init__(self, app: QApplication) -> None:
        self.app = app
        self.icon = QSystemTrayIcon()
        self.menu = QMenu()
        self.icon.setContextMenu(self.menu)
        self.icon.activated.connect(self.clicked)
        self.menu.aboutToShow.connect(self.build_menu)
        self.timer = QTimer()
        self.timer.timeout.connect(self.refresh)
        self.timer.start(3000)
        self.refresh()
        self.build_menu()
        self.icon.show()

    def summary(self, note: dict, running: bool) -> str:
        if not running:
            return "Buff: driver paused"
        if not note.get("connected"):
            return "Buff: controller off"
        if players_text(note):
            parts = ["Buff", players_text(note)]
        else:
            parts = ["Buff", "wired" if note.get("connection") == "wired" else "wireless"]
            if battery_text(note):
                parts.append(f"battery {battery_text(note)}")
            sig = ((note.get("controllers") or [{}])[0]).get("signal")
            if note.get("connection") == "wireless" and sig:
                parts.append(f"{sig['words']} signal")
        parts.append(note.get("profile_name") or "All games (default)")
        if note.get("desktop"):
            from buff import caps
            found = caps.current(note)
            how = "Player + G4" if caps.has(found, "PROFILE") and caps.has(found, "G4") else "the Quick Menu"
            parts.append(f"desktop mode ({how} to stop)")
        return " · ".join(parts)

    def refresh(self) -> None:
        note = status.read()
        running = bool(note) or driver_active()
        # With several controllers the gauge shows whichever battery is lowest.
        low = min((c for c in note.get("controllers") or [] if c.get("battery") is not None),
                  key=lambda c: c["battery"], default=note)
        from buff import batteryicon
        self.icon.setIcon(gauge(low.get("battery"), batteryicon.state_of(low)[0],
                                running and bool(note.get("connected"))))
        self.icon.setToolTip(self.summary(note, running))

    def build_menu(self) -> None:
        note = status.read()
        running = driver_active()
        m = self.menu
        m.clear()
        head = m.addAction(self.summary(note, running))
        head.setEnabled(False)
        m.addSeparator()

        pick = m.addMenu("Settings in use")
        group = QActionGroup(pick)
        current = status.choice()
        options = [(status.AUTO, "Follow the running game (automatic)"),
                   (status.DEFAULT, "All games (default)")]
        options += list(profiles.profiles().items())
        for value, label in options:
            a = QAction(label, pick)
            a.setCheckable(True)
            a.setChecked(value == current)
            a.triggered.connect(lambda _c=False, v=value: status.choose(v))
            group.addAction(a)
            pick.addAction(a)
            if value == status.DEFAULT and len(options) > 2:
                pick.addSeparator()

        m.addAction("Open Buff", self.open_app)
        if running and note.get("connected"):
            d = m.addAction("Desktop mode (the controller works the mouse)")
            d.setCheckable(True)
            d.setChecked(bool(note.get("desktop")))
            d.triggered.connect(lambda _on: status.ask_desktop())
        m.addSeparator()
        if running:
            from buff import device
            m.addAction("Stop the driver (" + device.stopped_effect().replace(
                            " until the driver starts again", " until you start it") + ")",
                        lambda: systemctl("stop", SERVICE))
        else:
            m.addAction("Start the driver", lambda: systemctl("start", SERVICE))
        m.addAction("Restart Buff (driver, icon and Quick Menu Overlay)", self.restart_all)
        m.addAction("Close the Quick Menu Overlay if it's stuck", self.close_menu)
        m.addSeparator()
        m.addAction("Hide this icon (the Quick Menu Overlay stops too)", self.app.quit)
        m.addAction("Quit Buff (driver, icon and Quick Menu Overlay)", self.quit_all)

    def restart_all(self) -> None:
        from buff import programs
        systemctl("restart", SERVICE)
        programs.start_tray(delay=1.5)  # a fresh icon and Quick Menu Overlay, after this one quits
        self.app.quit()

    def quit_all(self) -> None:
        systemctl("stop", SERVICE)
        self.app.quit()

    def close_menu(self) -> None:
        from buff import quickmenu
        quickmenu.send({"menu": "close"})

    def clicked(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.open_app()

    def open_app(self) -> None:
        subprocess.Popen([sys.executable, "-m", "buff.ui"], env=os.environ.copy(),
                         start_new_session=True)


class OverlayKeeper:
    """Runs the overlay program (Quick Menu, pop-ups) and starts it again if it stops:
    without it the controller's menu button does nothing. A few restarts at most in ten
    minutes, so an overlay that can't start on this desktop doesn't loop forever."""

    LIMIT, WINDOW = 5, 600.0
    TERM_GRACE = 3.0

    def __init__(self, launch=None, clock=None) -> None:
        import time
        self.launch = launch or (lambda: subprocess.Popen(
            [sys.executable, "-m", "buff.overlay"], env=os.environ.copy()))
        self.clock = clock or time.monotonic
        self.proc = None
        self.starts: list[float] = []
        self.stopped = False
        self.term_seen: float | None = None
        self.timer = None

    def start(self) -> None:
        self._launch()
        self.timer = QTimer()
        self.timer.timeout.connect(self.check)
        self.timer.start(2000)

    def _launch(self) -> None:
        now = self.clock()
        self.starts = [t for t in self.starts if now - t < self.WINDOW] + [now]
        self.term_seen = None
        self.proc = self.launch()

    def check(self) -> bool:
        """Start it again if it has stopped; True if it was started again."""
        if self.stopped or self.proc is None or self.proc.poll() is None:
            return False
        import signal
        from buff import programs
        if self.proc.returncode == programs.ALREADY_RUNNING:
            return False  # another copy runs: that one is the menu
        if self.proc.returncode in (0, -signal.SIGTERM):
            # Asked to stop (it closes neatly, so usually 0). Buff only does that along with
            # the tray (quitting, restarting, updating), so give it a moment: if this tray is
            # still here after it, something else stopped it, and the menu is needed.
            now = self.clock()
            if self.term_seen is None:
                self.term_seen = now
            if now - self.term_seen < self.TERM_GRACE:
                return False
        now = self.clock()
        if len([t for t in self.starts if now - t < self.WINDOW]) >= self.LIMIT:
            if self.timer:
                self.timer.stop()
            print("Buff's Quick Menu Overlay keeps stopping; not starting it again",
                  file=sys.stderr)
            return False
        self._launch()
        return True

    def stop(self) -> None:
        self.stopped = True
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()


def main() -> int:
    from buff import diagnose
    diagnose.install_crash_log()
    from buff import programs
    if not programs.only_one("tray"):
        print("Buff's tray icon is already running.", file=sys.stderr)
        return 0
    app = QApplication(sys.argv)
    app.setApplicationName("Buff")
    app.setQuitOnLastWindowClosed(False)
    # the Quick Menu Overlay and pop-ups: their own program, so they can be overlay windows
    # without turning the tray's own menus into overlays too
    keeper = OverlayKeeper()
    keeper.start()
    app.overlay_keeper = keeper  # kept alive for the app's lifetime
    app.aboutToQuit.connect(keeper.stop)
    if not QSystemTrayIcon.isSystemTrayAvailable():
        print("No system tray here (GNOME needs the 'AppIndicator' extension). "
              "Buff works without it.", file=sys.stderr)
        return app.exec()
    app.tray = Tray(app)  # kept alive for the app's lifetime
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
