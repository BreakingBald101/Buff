"""The quick menu and the volume/mic pop-ups: their own small program, started by Buff's
tray program, listening on the quick menu's socket (buff/quickmenu.py) for the driver.

They must show over a fullscreen game without taking the keyboard from it, or many games
minimize. On Wayland they're made "layer shell" surfaces on the overlay layer with no
keyboard (KDE's layer-shell-qt; the compositor must support the protocol, as KDE, Sway
and Hyprland do). Elsewhere they're X11 windows that bypass the window manager, which
never take focus either.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import json
import os
import signal
import socket
import sys

from PySide6.QtCore import QRectF, QSocketNotifier, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QApplication, QWidget

from buff import quickmenu

BG = QColor(18, 20, 26, 235)
FG = QColor(235, 238, 245)
DIM = QColor(150, 158, 175)
ACCENT = QColor(76, 154, 255)
ROW = 34
WIDTH = 460


LAYER_LIB = "libLayerShellQtInterface.so.6"
ANCHOR_TOP, ANCHOR_BOTTOM, ANCHOR_LEFT, ANCHOR_RIGHT = 1, 2, 4, 8
LAYER_OVERLAY = 3
KEYBOARD_NONE = 0
SCREEN_FROM_COMPOSITOR = 1


class _Margins(ctypes.Structure):
    _fields_ = [("left", ctypes.c_int), ("top", ctypes.c_int),
                ("right", ctypes.c_int), ("bottom", ctypes.c_int)]


def layer_shell_ready() -> bool:
    """Whether this process's windows are layer-shell surfaces."""
    return os.environ.get("QT_WAYLAND_SHELL_INTEGRATION") == "layer-shell" \
        and QApplication.platformName() == "wayland"


def make_layer(w: QWidget, anchors: int, margins: tuple[int, int, int, int]) -> bool:
    """Put a window on the overlay layer, without keyboard, pinned to the given edges.
    Must run before it's first shown. False if the library isn't there."""
    if not layer_shell_ready():
        return False
    try:
        lib = ctypes.CDLL(LAYER_LIB)
        from shiboken6 import Shiboken
    except (OSError, ImportError):
        return False
    w.winId()  # makes the QWindow
    handle = w.windowHandle()
    if handle is None:
        return False
    get = lib._ZN12LayerShellQt6Window3getEP7QWindow
    get.restype, get.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
    win = get(Shiboken.getCppPointer(handle)[0])
    if not win:
        return False
    for name, value in (("_ZN12LayerShellQt6Window8setLayerENS0_5LayerE", LAYER_OVERLAY),
                        ("_ZN12LayerShellQt6Window24setKeyboardInteractivityENS0_21KeyboardInteractivityE",
                         KEYBOARD_NONE),
                        ("_ZN12LayerShellQt6Window10setAnchorsE6QFlagsINS0_6AnchorEE", anchors),
                        ("_ZN12LayerShellQt6Window16setExclusiveZoneEi", -1)):
        f = getattr(lib, name)
        f.restype, f.argtypes = None, [ctypes.c_void_p, ctypes.c_int]
        f(win, value)
    # On the monitor the compositor calls active (where the focused game is), not the
    # first one; looked at each time it's shown
    if hasattr(lib, "_ZN12LayerShellQt6Window22setScreenConfigurationENS0_19ScreenConfigurationE"):
        f = lib._ZN12LayerShellQt6Window22setScreenConfigurationENS0_19ScreenConfigurationE
        f.restype, f.argtypes = None, [ctypes.c_void_p, ctypes.c_int]
        f(win, SCREEN_FROM_COMPOSITOR)
    elif hasattr(lib, "_ZN12LayerShellQt6Window26setWantsToBeOnActiveScreenEb"):
        f = lib._ZN12LayerShellQt6Window26setWantsToBeOnActiveScreenEb
        f.restype, f.argtypes = None, [ctypes.c_void_p, ctypes.c_bool]
        f(win, True)
    f = lib._ZN12LayerShellQt6Window10setMarginsERK8QMargins
    f.restype, f.argtypes = None, [ctypes.c_void_p, ctypes.POINTER(_Margins)]
    f(win, ctypes.byref(_Margins(*margins)))
    w.setProperty("layer_shell", True)
    return True


def _floating(w: QWidget) -> None:
    """Above everything, without taking the keyboard away from the game."""
    w.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                     | Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus
                     | Qt.WindowType.X11BypassWindowManagerHint)
    w.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    w.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)


def _place(w: QWidget, where: str) -> None:
    if w.property("layer_shell"):
        return  # the compositor places it by its anchors
    screen = QApplication.primaryScreen()
    if not screen:
        return
    g = screen.availableGeometry()
    if where == "right":
        w.move(g.right() - w.width() - 40, g.top() + 80)
    else:  # bottom middle
        w.move(g.center().x() - w.width() // 2, g.bottom() - w.height() - 90)


class Panel(QWidget):
    def __init__(self) -> None:
        super().__init__()
        _floating(self)
        self.setWindowTitle("Buff quick menu")
        self.menu: quickmenu.Menu | None = None
        self.saver = QTimer(self)
        self.saver.setSingleShot(True)
        self.saver.setInterval(600)
        self.saver.timeout.connect(self.save)
        self.ticker = QTimer(self)  # keeps the battery, time and volume fresh
        self.ticker.timeout.connect(self.refresh)
        self.layered = False

    def open(self) -> None:
        if self.menu is None:
            self.menu = quickmenu.Menu()
        else:
            self.menu.reload()
        self.setFixedSize(WIDTH, 70 + ROW * len(self.menu.ROWS) + 40)
        if not self.layered:
            self.layered = make_layer(self, ANCHOR_TOP | ANCHOR_RIGHT, (0, 80, 40, 0))
        _place(self, "right")
        self.show()
        self.raise_()
        self.ticker.start(3000)
        self.update()

    def close_menu(self) -> None:
        self.save()
        self.ticker.stop()
        self.hide()

    def press(self, button: str) -> None:
        if not self.menu or not self.isVisible():
            return
        self.menu.press(button)
        if self.menu.dirty:
            self.saver.start()
        self.update()

    def save(self) -> None:
        if self.menu:
            self.menu.save_now()

    def refresh(self) -> None:
        if self.menu and self.isVisible():
            self.menu.note = quickmenu.status.read() | {
                k: v for k, v in self.menu.note.items() if k == "profile_name"}
            self.menu.read_sound()
            self.update()

    def paintEvent(self, _event) -> None:
        if not self.menu:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(BG)
        p.drawRoundedRect(QRectF(self.rect()), 14, 14)
        f = QFont(self.font())
        f.setPointSizeF(11)
        f.setBold(True)
        p.setFont(f)
        p.setPen(FG)
        p.drawText(QRectF(20, 14, WIDTH - 40, 30), Qt.AlignmentFlag.AlignVCenter, self.menu.header())
        f.setBold(False)
        p.setFont(f)
        y = 56
        for name, value, selected in self.menu.lines():
            r = QRectF(10, y, WIDTH - 20, ROW - 4)
            if selected:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(ACCENT)
                p.drawRoundedRect(r, 8, 8)
            p.setPen(FG)
            p.drawText(r.adjusted(12, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, name)
            p.drawText(r.adjusted(0, 0, -12, 0),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       ("◀  " + value + "  ▶") if selected else value)
            y += ROW
        f.setPointSizeF(9)
        p.setFont(f)
        p.setPen(DIM)
        p.drawText(QRectF(20, y + 4, WIDTH - 40, 28), Qt.AlignmentFlag.AlignVCenter,
                   "D-pad: choose and change   ·   A: switch   ·   B or the menu button: close")
        p.end()


class Popup(QWidget):
    """A short-lived bar for volume, or a word for the mic."""

    def __init__(self) -> None:
        super().__init__()
        _floating(self)
        self.setWindowTitle("Buff")
        self.setFixedSize(320, 64)
        self.text = ""
        self.level: float | None = None
        self.hider = QTimer(self)
        self.hider.setSingleShot(True)
        self.hider.timeout.connect(self.hide)
        self.layered = False

    def flash(self, text: str, level: float | None = None) -> None:
        self.text, self.level = text, level
        if not self.layered:
            self.layered = make_layer(self, ANCHOR_BOTTOM, (0, 0, 0, 90))
        _place(self, "bottom")
        self.show()
        self.raise_()
        self.update()
        self.hider.start(1300)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(BG)
        p.drawRoundedRect(QRectF(self.rect()), 12, 12)
        f = QFont(self.font())
        f.setPointSizeF(11)
        p.setFont(f)
        p.setPen(FG)
        if self.level is None:
            p.drawText(QRectF(self.rect()), Qt.AlignmentFlag.AlignCenter, self.text)
        else:
            p.drawText(QRectF(16, 6, 288, 26), Qt.AlignmentFlag.AlignVCenter, self.text)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(60, 64, 76))
            p.drawRoundedRect(QRectF(16, 38, 288, 10), 5, 5)
            p.setBrush(ACCENT)
            p.drawRoundedRect(QRectF(16, 38, 288 * max(0.0, min(1.0, self.level)), 10), 5, 5)
        p.end()


class Overlay:
    """The socket the driver talks to, and the two kinds of window."""

    def __init__(self) -> None:
        self.panel = Panel()
        self.popup = Popup()
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        path = str(quickmenu.SOCKET)
        try:
            os.unlink(path)
        except OSError:
            pass
        self.sock.bind(path)
        os.chmod(path, 0o600)
        self.sock.setblocking(False)
        self.notifier = QSocketNotifier(self.sock.fileno(), QSocketNotifier.Type.Read)
        self.notifier.activated.connect(self.receive)

    def receive(self) -> None:
        while True:
            try:
                data = self.sock.recv(4096)
            except (BlockingIOError, OSError):
                return
            try:
                self.handle(json.loads(data))
            except (ValueError, TypeError, AttributeError):
                continue

    def handle(self, m: dict) -> None:
        if m.get("menu") == "open":
            self.panel.open()
        elif m.get("menu") == "close":
            self.panel.close_menu()
        elif m.get("menu") == "nav":
            self.panel.press(str(m.get("button")))
        elif m.get("osd") == "volume" and isinstance(m.get("value"), int):
            self.popup.flash(f"Headset volume {m['value']}%", m["value"] / 100)
        elif m.get("osd") == "mic":
            self.popup.flash("Mic muted" if m.get("muted") else "Mic on")

    def close(self) -> None:
        self.panel.save()
        try:
            os.unlink(str(quickmenu.SOCKET))
        except OSError:
            pass


def main() -> int:
    """Run the overlay on its own. On Wayland with layer-shell-qt the windows become
    overlay-layer surfaces; otherwise, under X11 (or XWayland), windows that bypass the
    window manager. Both leave the game's keyboard focus alone."""
    wayland = os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_SESSION_TYPE") == "wayland"
    if wayland and ctypes.util.find_library("LayerShellQtInterface"):
        os.environ["QT_WAYLAND_SHELL_INTEGRATION"] = "layer-shell"
    elif os.environ.get("DISPLAY"):
        os.environ["QT_QPA_PLATFORM"] = "xcb"  # override-redirect windows never take focus
    app = QApplication(sys.argv)
    app.setApplicationName("Buff overlay")
    app.setQuitOnLastWindowClosed(False)
    try:
        overlay = Overlay()
    except OSError as e:
        print(f"Buff overlay: already running ({e})", file=sys.stderr)
        return 0
    app.aboutToQuit.connect(overlay.close)
    signal.signal(signal.SIGTERM, lambda *_: app.quit())
    parent = os.getppid()

    def check_parent() -> None:  # lets Python see signals while Qt waits, too
        if parent != 1 and os.getppid() != parent:  # the tray is gone: so is the menu
            app.quit()
    tick = QTimer()
    tick.start(500)
    tick.timeout.connect(check_parent)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
