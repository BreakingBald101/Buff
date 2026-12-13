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

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QPainter, QPixmap, QPolygonF
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from buff import profiles, status
from buff.ui import SERVICE, battery_text, driver_active, players_text, systemctl

GREEN, YELLOW, RED, GREY = "#66bb6a", "#f2c94c", "#eb5757", "#8b949e"


def gauge(level: int | None, charging: bool, connected: bool) -> QIcon:
    """A battery-shaped icon filled to the level."""
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    body = QRectF(4, 16, 50, 32)
    colour = QColor(GREY)
    if connected and level is not None:
        colour = QColor(GREEN if level > 30 else YELLOW if level > 15 else RED)
    p.setPen(colour)
    p.setBrush(Qt.BrushStyle.NoBrush)
    pen = p.pen()
    pen.setWidthF(4)
    p.setPen(pen)
    p.drawRoundedRect(body, 6, 6)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(colour)
    p.drawRoundedRect(QRectF(55, 26, 6, 12), 2, 2)  # the battery's nub
    if connected and level is not None:
        p.drawRoundedRect(QRectF(9, 21, 40 * max(level, 4) / 100, 22), 3, 3)
    if charging:
        p.setBrush(QColor("#ffffff"))
        p.drawPolygon(QPolygonF([QPointF(32, 12), QPointF(18, 34), QPointF(29, 34),
                                 QPointF(24, 52), QPointF(40, 28), QPointF(29, 28)]))
    p.end()
    return QIcon(pm)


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
            parts = ["Buff", "cable" if note.get("connection") == "wired" else "wireless"]
            if battery_text(note):
                parts.append(f"battery {battery_text(note)}")
        parts.append(note.get("profile_name") or "All games (default)")
        if note.get("desktop"):
            parts.append("desktop mode (Player + G4 to stop)")
        return " · ".join(parts)

    def refresh(self) -> None:
        note = status.read()
        running = bool(note) or driver_active()
        # With several controllers the gauge shows whichever battery is lowest.
        low = min((c for c in note.get("controllers") or [] if c.get("battery") is not None),
                  key=lambda c: c["battery"], default=note)
        self.icon.setIcon(gauge(low.get("battery"),
                                low.get("charging") == status.CHARGING,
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
        m.addSeparator()
        if running:
            m.addAction("Stop the driver (games see the controller as Linux does)",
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
    app.overlay = subprocess.Popen([sys.executable, "-m", "buff.overlay"], env=os.environ.copy())
    app.aboutToQuit.connect(app.overlay.terminate)
    if not QSystemTrayIcon.isSystemTrayAvailable():
        print("No system tray here (GNOME needs the 'AppIndicator' extension). "
              "Buff works without it.", file=sys.stderr)
        return app.exec()
    app.tray = Tray(app)  # kept alive for the app's lifetime
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
