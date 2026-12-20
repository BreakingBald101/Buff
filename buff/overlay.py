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
import time

from PySide6.QtCore import QRectF, QSocketNotifier, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget

from buff import battery, quickmenu, tuning

BG = QColor(18, 20, 26, 235)
FG = QColor(235, 238, 245)
DIM = QColor(150, 158, 175)
ACCENT = QColor(76, 154, 255)
ROW = 36
WIDTH = 460


LAYER_LIB = "libLayerShellQtInterface.so.6"
from buff.quickmenu import ANCHOR_BOTTOM, ANCHOR_LEFT, ANCHOR_TOP, menu_spot  # noqa: E402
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


def target_screen():
    """The monitor the game is on, else the main one."""
    from buff.gamescreen import game_screen
    try:
        return game_screen() or QApplication.primaryScreen()
    except Exception:  # noqa: BLE001 - never stop a pop-up over this
        return QApplication.primaryScreen()


def make_layer(w: QWidget, anchors: int, margins: tuple[int, int, int, int],
               screen=None) -> bool:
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
    # On the game's monitor when Buff could tell which it is; otherwise on the one the
    # compositor calls active. Looked at each time it's shown.
    if screen is not None and hasattr(lib, "_ZN12LayerShellQt6Window9setScreenEP7QScreen"):
        f = lib._ZN12LayerShellQt6Window9setScreenEP7QScreen
        f.restype, f.argtypes = None, [ctypes.c_void_p, ctypes.c_void_p]
        f(win, Shiboken.getCppPointer(screen)[0])
    elif hasattr(lib, "_ZN12LayerShellQt6Window22setScreenConfigurationENS0_19ScreenConfigurationE"):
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


# Which monitor a window was set up on is kept as the monitor's NAME, never Qt's screen
# object: Qt deletes that object when a monitor goes away or is re-made (a game changing
# the display mode can do it), and reading a kept one afterwards crashed the overlay.
# Any monitor coming or going also counts as a change, so the next pop-up is set up again.
SCREENS = {"changes": 0}


def screens_changed(*_args) -> None:
    SCREENS["changes"] += 1


def screen_key(screen) -> str:
    return f"{SCREENS['changes']}:{screen.name()}" if screen is not None else ""


def screen_named(key) -> object:
    """The live screen a window was set up on (None if it's gone)."""
    if not isinstance(key, str) or ":" not in key:
        return None
    changes, name = key.split(":", 1)
    if changes != str(SCREENS["changes"]):
        return None
    return next((s for s in QApplication.screens() if s.name() == name), None)


def onto_game(w: QWidget, anchors: int, margins: tuple[int, int, int, int]) -> bool:
    """Set a small pop-up up on the game's monitor; moved there (hidden first) if it's
    showing on another. True when it's a layer-shell window."""
    screen = target_screen()
    if w.property("on_screen") != screen_key(screen) or not w.property("layer_shell"):
        if w.isVisible():
            w.hide()
        w.setProperty("on_screen", screen_key(screen))
        return make_layer(w, anchors, margins, screen)
    return True


def _floating(w: QWidget) -> None:
    """Above everything, without taking the keyboard away from the game."""
    w.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                     | Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus
                     | Qt.WindowType.X11BypassWindowManagerHint)
    w.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    w.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)


PREVIEW_FOR = 4000  # ms the preview stays after the last change
LOOK_KEYS = {"position": "menu_position", "x": "menu_x", "y": "menu_y", "size": "menu_size",
             "opacity": "menu_opacity", "accent": "menu_accent"}


def safe_paint(draw):
    """A drawing error mustn't take the overlay down: Qt crashes outright if one escapes
    halfway through painting. Skip that frame instead (once logged)."""
    import functools

    @functools.wraps(draw)
    def wrapped(self, event) -> None:
        try:
            draw(self, event)
        except Exception:  # noqa: BLE001
            if not getattr(self, "_paint_failed", False):
                self._paint_failed = True
                import traceback
                traceback.print_exc()
    return wrapped


HISTORY_LIMITS = {"rows": (4, 30), "seconds": (2, 60), "opacity": (0.3, 1.0),
                  "x": (0.0, 1.0), "y": (0.0, 1.0)}


def history_value(key: str, value):
    """An unsaved history setting from the app, checked; None if it isn't usable."""
    t = quickmenu.tuning
    if key in HISTORY_LIMITS:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
            return None
        lo, hi = HISTORY_LIMITS[key]
        value = max(lo, min(hi, value))
        return int(value) if key == "rows" else float(value)
    if key in ("timing", "right_stick"):
        return value if isinstance(value, bool) else None
    if not isinstance(value, str):
        return None
    if key == "position":
        return value if value in t.MENU_POSITIONS else None
    if key == "size":
        return value if value in t.MENU_SIZES else None
    return None


def apply_look(look, over: dict) -> None:
    """Look settings from the app that aren't saved yet, for the preview."""
    for key, attr in LOOK_KEYS.items():
        v = over.get(key)
        if v is None:
            continue
        if attr in ("menu_x", "menu_y", "menu_opacity"):
            if isinstance(v, (int, float)):
                setattr(look, attr, max(0.5 if attr == "menu_opacity" else 0.0, min(1.0, float(v))))
        elif not isinstance(v, str):
            continue
        elif attr == "menu_position" and v in quickmenu.tuning.MENU_POSITIONS \
                or attr == "menu_size" and v in quickmenu.tuning.MENU_SIZES \
                or attr == "menu_accent" and isinstance(v, str) and QColor(v).isValid():
            setattr(look, attr, v)


def short_button(name: str) -> str:
    """G1, P3, S2: an extra button's name as printed on the controller ('' for none)."""
    if name.endswith("_HOLD"):
        return "Hold " + short_button(name[:-5])
    return {"auto": "", "CHORD": "Home + LS", "PADDLE_L1": "P1", "PADDLE_L2": "P2", "PADDLE_R1": "P3", "PADDLE_R2": "P4",
            "SAX_L": "S1", "SAX_R": "S2"}.get(name, "" if name == "none" else name)


def set_accent(colour: str) -> None:
    """The highlight colour for the menu and pop-ups."""
    global ACCENT
    c = QColor(colour)
    if c.isValid():
        ACCENT = c


def _place(w: QWidget, where: str) -> None:
    if w.property("layer_shell"):
        return  # the compositor places it by its anchors
    screen = screen_named(w.property("on_screen")) or QApplication.primaryScreen()
    if not screen:
        return
    g = screen.availableGeometry()
    if where == "right":
        w.move(g.right() - w.width() - 40, g.top() + 80)
    elif where == "left":
        w.move(g.left() + 40, g.top() + 80)
    elif where == "center":
        w.move(g.center().x() - w.width() // 2, g.top() + 80)
    elif where == "top_left":
        w.move(g.left() + 24, g.top() + 24)
    else:  # bottom middle
        w.move(g.center().x() - w.width() // 2, g.bottom() - w.height() - 90)


def player_position(window, screen, position, x, y, scale, width):
    players = quickmenu.status.read().get("controllers", [])
    if len(players) < 2:
        return position, x, y, scale
    # Reserve a column per connected pad, including gaps in player numbers.
    numbers = sorted({c["player"] for c in players} | {window.player})
    sw = screen.availableGeometry().width() if screen else 1920
    scale = min(scale, (sw / len(numbers) - 12) / width)
    left = (numbers.index(window.player) + .5) * sw / len(numbers) - width * scale / 2
    return "custom", left / max(1, sw - width * scale), y, scale


class Panel(QWidget):
    player = 1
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
        self.scale = 1.0
        self.visible_rows = 99  # how many rows fit on the screen
        self.tall = 0  # the height of the screen it's on (0: not shown yet)
        self.held_to: tuple | None = None  # without layer shell: how it's pinned (settle)
        self.reach = 0  # the height it may take from the edge it's held to (0: the screen)
        self.previewing = False  # shown by the app while its look is being changed
        self.shown_look: dict = {}
        self.preview_end = QTimer(self)
        self.preview_end.setSingleShot(True)
        self.preview_end.setInterval(PREVIEW_FOR)
        self.preview_end.timeout.connect(self.end_preview)
        self.first = 0  # the first row shown, when a page is longer than that

    def open(self, look_over: dict | None = None) -> None:
        if look_over is None:  # the real thing: not a preview any more
            self.previewing = False
            self.preview_end.stop()
        if self.menu is None:
            self.menu = quickmenu.Menu(quickmenu.page_path(self.player), self.player)
        else:
            self.menu.reload()
        self.menu.shortcut = getattr(self, "shortcut", "")
        look = self.menu.look
        apply_look(look, look_over or {})
        set_accent(look.menu_accent)
        self.scale = quickmenu.tuning.MENU_SIZES.get(look.menu_size, 1.0)
        self.first = 0
        screen = target_screen()
        position, x, y, self.scale = player_position(
            self, screen, look.menu_position, look.menu_x, look.menu_y, self.scale, WIDTH)
        self.reach = 0
        g = screen.availableGeometry() if screen else None
        self.tall = g.height() if g else 1080
        self.fit()
        anchors, margins, point = menu_spot(position, x, y,
                                            (g.width(), g.height()) if g else (1920, 1080),
                                            (self.width(), self.height()))
        # how much height that leaves, from the edge it's held to
        sh = g.height() if g else 1080
        held = margins[1] if anchors & ANCHOR_TOP else margins[3] if anchors & ANCHOR_BOTTOM else 0
        self.reach = sh - held - 20 if held else 0
        self.fit()
        # (each time, while it's hidden: the position may have changed)
        self.layered = make_layer(self, anchors, margins, screen)
        self.held_to = None
        if not self.layered and g:
            self.held_to = (anchors, g.top(), g.height(), margins[3])
            self.move(g.left() + point[0], g.top() + point[1])
            self.settle()
        self.show()
        self.raise_()
        self.ticker.start(3000)
        self.update()

    def settle(self) -> None:
        """Without layer shell nothing keeps a page of another height in its place: hold it
        by its bottom edge, or its middle, as the layer shell would."""
        if self.held_to:
            anchors, top, tall, below = self.held_to
            if anchors & ANCHOR_BOTTOM:
                self.move(self.x(), top + tall - below - self.height())
            elif not anchors & ANCHOR_TOP:
                self.move(self.x(), top + (tall - self.height()) // 2)

    def fit(self) -> None:
        """As tall as the page's rows, on the screen it's on."""
        if self.menu:
            tall = self.tall or 1080
            room = min(tall - 120, self.reach or tall) / self.scale - 20
            self.visible_rows = max(4, int((room - 142) // ROW))
            h = 72 + ROW * min(len(self.menu.ROWS), self.visible_rows) + 70
            self.setFixedSize(round(WIDTH * self.scale), round(h * self.scale))
            self.follow()
            self.settle()

    def follow(self) -> None:
        """Scroll a long page so the chosen row is on show."""
        m = self.menu
        if not m:
            return
        n = len(m.ROWS)
        if m.row < self.first:
            self.first = m.row
        elif m.row >= self.first + self.visible_rows:
            self.first = m.row - self.visible_rows + 1
        self.first = max(0, min(self.first, n - self.visible_rows))

    def preview(self, look_over: dict) -> None:
        """Show the menu as it will look, while the app's look settings are changed; it
        hides by itself a few seconds after the last change. A real menu that's open just
        takes the new look."""
        if self.isVisible() and not self.previewing:
            apply_look(self.menu.look, look_over)
            set_accent(self.menu.look.menu_accent)
            self.update()
            return
        placed = ("position", "x", "y", "size")
        if self.isVisible() and self.menu and all(
                look_over.get(k) == self.shown_look.get(k) for k in placed):
            apply_look(self.menu.look, look_over)  # colour or background: no need to move it
            set_accent(self.menu.look.menu_accent)
            self.update()
        else:
            self.hide()
            self.open(look_over)
            self.previewing = True
        self.shown_look = dict(look_over)
        self.preview_end.start()

    def end_preview(self) -> None:
        if self.previewing:
            self.previewing = False
            self.close_menu()

    def close_menu(self) -> None:
        self.save()
        if self.menu:
            self.menu.go("main")
        self.ticker.stop()
        self.hide()

    def press(self, button: str, steps: int = 1) -> None:
        if not self.menu or not self.isVisible():
            return
        page = self.menu.page
        voice = self.menu.cfg.voice
        self.menu.press(button, steps)
        if self.menu.page != page:
            self.first = 0
            self.fit()
        self.follow()
        if self.menu.dirty:
            if self.menu.cfg.voice != voice:
                self.saver.stop()
                self.save()  # don't wait for the slider debounce on a preset switch
            else:
                self.saver.start()
        self.update()

    def save(self) -> None:
        if self.menu:
            self.menu.save_now()

    def refresh(self) -> None:
        if self.menu and self.isVisible():
            m = self.menu
            before = m.ROWS
            m.note = m.player_note() | {k: v for k, v in m.note.items() if k == "profile_name"}
            m.read_sound()
            rows = m.ROWS
            if rows != before:  # a controller came or went: stay on the same row
                row = before[min(m.row, len(before) - 1)]
                m.row = rows.index(row) if row in rows else min(m.row, len(rows) - 1)
                self.fit()
            self.update()

    @safe_paint
    def paintEvent(self, _event) -> None:
        if not self.menu:
            return
        m = self.menu
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(self.scale, self.scale)
        H = self.height() / self.scale  # the height at the normal size
        card = QRectF(0, 0, WIDTH, H).adjusted(1, 1, -1, -1)
        grad = QLinearGradient(0, 0, 0, H)
        alpha = round(255 * m.look.menu_opacity)
        grad.setColorAt(0, QColor(30, 33, 42, alpha))
        grad.setColorAt(1, QColor(16, 18, 24, alpha))
        p.setBrush(grad)
        p.setPen(QPen(QColor(255, 255, 255, 28), 1))
        p.drawRoundedRect(card, 18, 18)

        # header: a small accent mark, the title, and on the right the time and battery
        f = QFont(self.font())
        f.setPointSizeF(12)
        f.setBold(True)
        p.setFont(f)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ACCENT)
        p.drawRoundedRect(QRectF(22, 24, 6, 20), 3, 3)
        p.setPen(FG)
        title = "Buff" if m.page == "main" else quickmenu.PAGE_TITLES[m.page]
        title = f"P{self.player}  {title}"
        title_font = QFont(f)
        f.setBold(False)
        f.setPointSizeF(10)
        p.setFont(f)
        p.setPen(DIM)
        from buff import batteryicon
        c = (m.note.get("controllers") or [{}])[0]
        x = WIDTH - 22  # right to left: the time, the signal bars, the battery
        clock = time.strftime("%H:%M")
        w = p.fontMetrics().horizontalAdvance(clock)
        p.drawText(QRectF(x - w, 16, w, 36), Qt.AlignmentFlag.AlignVCenter, clock)
        x -= w + 12
        if c.get("connection") == "wireless":
            sig = c.get("signal")
            p.drawPixmap(int(x - 20), 24, batteryicon.signal_pixmap(sig["bars"] if sig else None, 20))
            x -= 28
        if c.get("battery") is not None:
            state = batteryicon.state_of(c)[0]
            words = f"{c['battery']}%"
            if m.page != "main":
                pass  # the icon says the rest; the page's title needs the room
            elif state == battery.DRAINING and c.get("hours_left"):
                words += " · " + battery.describe(c["hours_left"]).replace("about ", "~")
            elif state == battery.PROBLEM:
                words += " · charging problem"
            w = p.fontMetrics().horizontalAdvance(words)
            p.drawText(QRectF(x - w, 16, w, 36), Qt.AlignmentFlag.AlignVCenter, words)
            x -= w + 4
            p.drawPixmap(int(x - 28), 20, batteryicon.pixmap(c["battery"], state, True, 28))
            x -= 28
        # the title takes what's left, shortened with "…" if it must
        p.setFont(title_font)
        p.setPen(FG)
        room = int(x - 12 - 38)
        p.drawText(QRectF(38, 16, room, 36), Qt.AlignmentFlag.AlignVCenter,
                   p.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, room))
        f.setBold(False)
        f.setPointSizeF(10)
        p.setFont(f)
        p.setPen(QPen(QColor(255, 255, 255, 22), 1))
        p.drawLine(22, 62, WIDTH - 22, 62)

        f.setPointSizeF(10.5)
        p.setFont(f)
        y = 72
        rows = list(enumerate(m.ROWS))[self.first:self.first + self.visible_rows]
        more_above, more_below = self.first > 0, self.first + self.visible_rows < len(m.ROWS)
        for i, row in rows:
            name, value, selected = m.name(row), m.value(row), i == m.row
            r = QRectF(12, y, WIDTH - 24, ROW - 4)
            if selected:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(ACCENT.red(), ACCENT.green(), ACCENT.blue(), 46))
                p.drawRoundedRect(r, 10, 10)
                p.setBrush(ACCENT)
                p.drawRoundedRect(QRectF(r.left() + 2, r.top() + 7, 3, r.height() - 14), 1.5, 1.5)
            kind, level = m.kind(row)
            p.setPen(FG if selected or kind != "back" else DIM)
            label = ("‹  " + name) if kind == "back" else name
            p.drawText(r.adjusted(16, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, label)
            vr = r.adjusted(0, 0, -14, 0)
            fm = QFontMetrics(f)
            room = vr.width() - fm.horizontalAdvance(label) - 40  # what a value may take

            def fit(text: str, less: float = 0) -> str:
                return fm.elidedText(text, Qt.TextElideMode.ElideRight, max(20, int(room - less)))
            if kind == "nav":
                p.setPen(DIM if not selected else FG)
                p.drawText(vr, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, "›")
            elif kind == "toggle":
                on = bool(level)
                pill = QRectF(vr.right() - 38, vr.center().y() - 10, 38, 20)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(ACCENT if on else QColor(70, 76, 92))
                p.drawRoundedRect(pill, 10, 10)
                p.setBrush(QColor(250, 250, 252))
                knob = pill.right() - 18 if on else pill.left() + 2
                p.drawEllipse(QRectF(knob, pill.top() + 2, 16, 16))
            elif kind == "slider":
                bar = QRectF(vr.right() - 110, vr.center().y() - 3, 110, 6)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(70, 76, 92))
                p.drawRoundedRect(bar, 3, 3)
                p.setBrush(ACCENT if selected else QColor(160, 170, 190))
                p.drawRoundedRect(QRectF(bar.left(), bar.top(),
                                         max(6.0, bar.width() * max(0.0, min(1.0, level or 0))), 6), 3, 3)
                p.setPen(FG if selected else DIM)
                p.drawText(vr.adjusted(0, 0, -122, 0),
                           Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, fit(value, 122))
            elif kind != "back":
                text = value.replace("  (A to use)", "")
                if row in quickmenu.PRESETS:  # what it would set, not what's set now
                    text = f"‹ {text} ›   Ⓐ" if selected else "choose"
                p.setPen(ACCENT if (selected and kind == "action") else (FG if selected else DIM))
                shown = ("‹ " + text + " ›") if selected and kind == "choice" else text
                p.drawText(vr, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, fit(shown))
            y += ROW

        if more_above or more_below:
            p.setPen(DIM)
            p.drawText(QRectF(WIDTH - 60, 62, 40, 12), Qt.AlignmentFlag.AlignCenter,
                       "▲" if more_above else "")
            p.drawText(QRectF(WIDTH - 60, y - 2, 40, 12), Qt.AlignmentFlag.AlignCenter,
                       "▼" if more_below else "")
        # footer: a word after an action, then the buttons
        f.setPointSizeF(9)
        p.setFont(f)
        y = H - 58
        if m.message:
            p.setPen(ACCENT)
            p.drawText(QRectF(22, y, WIDTH - 44, 22), Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(m.message, Qt.TextElideMode.ElideRight, WIDTH - 44))
        p.setPen(QPen(QColor(255, 255, 255, 22), 1))
        p.drawLine(22, H - 34, WIDTH - 22, H - 34)
        hints = [("✥", "move"), ("Ⓐ", "open · use"), ("Ⓑ", "back" if m.page != "main" else "close")]
        own = short_button(getattr(self, "shortcut", "") or m.look.menu_button)
        if own:  # its own button closes it from any page
            hints.append((own, "close"))
        x = 22.0
        fm = QFontMetrics(f)
        for glyph, word in hints:
            p.setPen(FG)
            p.drawText(QRectF(x, H - 30, fm.horizontalAdvance(glyph) + 2, 24), Qt.AlignmentFlag.AlignVCenter, glyph)
            x += fm.horizontalAdvance(glyph) + 6
            p.setPen(DIM)
            p.drawText(QRectF(x, H - 30, 160, 24), Qt.AlignmentFlag.AlignVCenter, word)
            x += fm.horizontalAdvance(word) + 22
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

    def flash(self, text: str, level: float | None = None, seconds: float = 1.3) -> None:
        self.text, self.level = text, level
        width = max(320, QFontMetrics(self._font()).horizontalAdvance(text) + 48)
        self.setFixedSize(min(width, 720), 64)
        self.layered = onto_game(self, ANCHOR_BOTTOM, (0, 0, 0, 90))
        _place(self, "bottom")
        self.show()
        self.raise_()
        self.update()
        self.hider.start(round(seconds * 1000))

    def _font(self) -> QFont:
        f = QFont(self.font())
        f.setPointSizeF(11)
        return f

    @safe_paint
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
            w = self.width() - 32
            p.drawText(QRectF(16, 6, w, 26), Qt.AlignmentFlag.AlignVCenter, self.text)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(60, 64, 76))
            p.drawRoundedRect(QRectF(16, 38, w, 10), 5, 5)
            p.setBrush(ACCENT)
            p.drawRoundedRect(QRectF(16, 38, w * max(0.0, min(1.0, self.level)), 10), 5, 5)
        p.end()


class Badge(QWidget):
    """A small low-battery mark that stays in the top-left corner until it's charged."""

    def __init__(self) -> None:
        super().__init__()
        _floating(self)
        self.setWindowTitle("Buff battery")
        self.setFixedSize(150, 34)
        self.level = 0
        self.layered = False

    def show_level(self, level: int | None) -> None:
        if level is None:
            self.hide()
            return
        self.level = level
        self.layered = onto_game(self, ANCHOR_TOP | ANCHOR_LEFT, (24, 24, 0, 0))
        _place(self, "top_left")
        self.show()
        self.update()

    @safe_paint
    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(BG)
        p.drawRoundedRect(QRectF(self.rect()), 9, 9)
        red = QColor(239, 83, 80) if self.level <= 5 else QColor(255, 167, 38)
        p.setPen(red)  # a little battery outline, filled to the level
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(12, 10, 26, 14), 3, 3)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(red)
        p.drawRect(QRectF(38, 14, 3, 6))
        p.drawRect(QRectF(14, 12, max(2.0, 22 * self.level / 100), 10))
        f = QFont(self.font())
        f.setPointSizeF(10)
        p.setFont(f)
        p.setPen(FG)
        p.drawText(QRectF(48, 0, 100, 34), Qt.AlignmentFlag.AlignVCenter, f"Battery {self.level}%")
        p.end()


CHIP_COLOURS = {"A": QColor(96, 200, 96), "B": QColor(235, 87, 87), "X": QColor(76, 154, 255),
                "Y": QColor(245, 200, 60)}


class History(QWidget):
    player = 1
    """The buttons you press, newest at the bottom, older ones rising and fading away,
    with the time between presses, for practising combos and timing. How many rows, how
    long they stay, where, how big and how solid: the settings' [quick_menu] history_*."""
    ROW, WIDE, FADE = 34, 300, 2.5  # row height and width at normal size; seconds fading
    SAMPLE = [(["L↓"], None), (["L↘"], 48), (["L→", "X"], 52), (["LB"], 410), (["A", "B"], 230)]

    def __init__(self) -> None:
        super().__init__()
        _floating(self)
        self.setWindowTitle("Buff button history")
        self.look = quickmenu.tuning.Config()
        self.scale = 1.0
        self.rows: list[dict] = []  # {"keys": [...], "t": when, "gap": ms or None}
        self.held: list[str] = []
        self.layered = False
        self.live = False  # turned on with its button (not just a preview)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.preview_end = QTimer(self)
        self.preview_end.setSingleShot(True)
        self.preview_end.setInterval(PREVIEW_FOR)
        self.preview_end.timeout.connect(self.end_preview)
        self.shown_look: dict = {}

    def show_with(self, over: dict | None = None) -> None:
        """Size and place it by the settings (and any unsaved ones from the app), and show."""
        self.look = quickmenu.tuning.load(quickmenu.tuning.CONFIG_PATH)
        for key, value in (over or {}).items() if isinstance(over, dict) else ():
            value = history_value(key, value)
            if value is not None and hasattr(self.look, "history_" + key):
                setattr(self.look, "history_" + key, value)
        self.scale = quickmenu.tuning.MENU_SIZES.get(self.look.history_size, 1.0)
        rows = max(4, min(30, int(self.look.history_rows)))
        screen = target_screen()
        g = screen.availableGeometry() if screen else None
        sh = g.height() if g else 1080
        position, x, y, self.scale = player_position(
            self, screen, self.look.history_position, self.look.history_x,
            self.look.history_y, self.scale, self.WIDE)
        rows = min(rows, int((sh / self.scale - 120 - 76) // self.ROW))  # always fits
        self.rows = self.rows[-rows:]
        self.setFixedSize(round(self.WIDE * self.scale), round((76 + self.ROW * rows) * self.scale))
        anchors, margins, point = menu_spot(position, x, y,
                                            (g.width(), sh) if g else (1920, 1080),
                                            (self.width(), self.height()))
        self.hide()
        self.layered = make_layer(self, anchors, margins, screen)
        if not self.layered and g:
            self.move(g.left() + point[0], g.top() + point[1])
        self.show()
        self.timer.start(33)

    def on(self) -> None:
        self.live = True
        self.preview_end.stop()
        self.rows, self.held = [], []
        self.show_with()

    def off(self) -> None:
        self.live = False
        self.timer.stop()
        self.hide()

    def preview(self, over: dict) -> None:
        """Show it with a few sample presses, as it will look, for a few seconds."""
        if self.live:  # already on for real: just take the new look
            self.show_with(over)
            return
        if over != self.shown_look or not self.isVisible():
            now = time.monotonic()
            self.rows = [{"keys": k, "t": now - 0.4 * (len(self.SAMPLE) - i), "gap": gap}
                         for i, (k, gap) in enumerate(self.SAMPLE)]
            self.held = ["RT"]
            self.show_with(over)
        self.shown_look = dict(over)
        self.preview_end.start()

    def end_preview(self) -> None:
        if not self.live:
            self.timer.stop()
            self.hide()

    def add(self, new: list[str], held: list[str]) -> None:
        now = time.monotonic()
        self.held = held
        if new:
            last = self.rows[-1] if self.rows else None
            if last and now - last["t"] < 0.05:  # pressed together: one row
                last["keys"] += [k for k in new if k not in last["keys"]]
            else:
                gap = round((now - last["t"]) * 1000) if last and now - last["t"] < 3 else None
                self.rows.append({"keys": list(new), "t": now, "gap": gap})
                self.rows = self.rows[-self.max_rows():]
        self.update()

    def max_rows(self) -> int:
        return max(1, round((self.height() / self.scale - 76) / self.ROW))

    def life(self) -> float:
        return self.look.history_seconds if not self.preview_end.isActive() else 3600.0

    def tick(self) -> None:
        now = time.monotonic()
        self.rows = [r for r in self.rows if now - r["t"] < self.life() + self.FADE]
        self.update()

    def chips(self, p: QPainter, keys: list[str], x: float, y: float, alpha: float) -> None:
        fm = QFontMetrics(p.font())
        for i, k in enumerate(keys):
            if i:
                p.setPen(QColor(150, 156, 170, round(200 * alpha)))
                p.drawText(QRectF(x, y, 14, 24), Qt.AlignmentFlag.AlignCenter, "+")
                x += 14
            w = max(26, fm.horizontalAdvance(k) + 16)
            c = QColor(CHIP_COLOURS.get(k, QColor(70, 78, 96)))
            c.setAlpha(round(230 * alpha))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(QRectF(x, y, w, 24), 7, 7)
            p.setPen(QColor(255, 255, 255, round(255 * alpha)))
            p.drawText(QRectF(x, y, w, 24), Qt.AlignmentFlag.AlignCenter, k)
            x += w + 2

    @safe_paint
    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(self.scale, self.scale)
        W, H = self.WIDE, self.height() / self.scale  # sizes at the normal scale
        r = QRectF(0, 0, W, H).adjusted(1, 1, -1, -1)
        g = QLinearGradient(0, 0, 0, r.height())
        solid = max(0.3, min(1.0, self.look.history_opacity))
        g.setColorAt(0, QColor(26, 29, 38, round(200 * solid)))
        g.setColorAt(1, QColor(16, 18, 24, round(255 * solid)))
        p.setPen(QPen(QColor(255, 255, 255, 28), 1))
        p.setBrush(g)
        p.drawRoundedRect(r, 14, 14)
        f = QFont(self.font())
        f.setPointSizeF(10.5)
        f.setBold(True)
        p.setFont(f)
        p.setPen(FG)
        title = f"P{self.player}  Button history" + ("  (preview)" if not self.live else "")
        p.drawText(QRectF(16, 10, W - 30, 24), Qt.AlignmentFlag.AlignVCenter, title)
        own = short_button(getattr(self, "shortcut", "") or self.look.history_button)
        if own:  # its own button hides it again
            f.setBold(False)
            f.setPointSizeF(9)
            p.setFont(f)
            p.setPen(QColor(150, 156, 170))
            p.drawText(QRectF(16, 10, W - 32, 24),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       f"{own} hides")
        f.setBold(False)
        f.setPointSizeF(9)
        p.setFont(f)
        now = time.monotonic()
        bottom = H - 44
        life = self.life()
        for i, row in enumerate(reversed(self.rows)):
            y = bottom - (i + 1) * self.ROW
            if y < 40:
                break
            age = now - row["t"]
            alpha = 1.0 if age < life else max(0.0, 1 - (age - life) / self.FADE)
            alpha *= 1.0 if i == 0 else 0.85
            self.chips(p, row["keys"], 16, y + 5, alpha)
            if row["gap"] is not None and self.look.history_timing:
                p.setPen(QColor(150, 156, 170, round(230 * alpha)))
                p.drawText(QRectF(W - 100, y + 5, 84, 24),
                           Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                           f"+{row['gap']} ms")
        p.setPen(QPen(QColor(255, 255, 255, 30), 1))
        p.drawLine(16, H - 40, W - 16, H - 40)
        p.setPen(QColor(150, 156, 170))
        p.drawText(QRectF(16, H - 36, 60, 28), Qt.AlignmentFlag.AlignVCenter, "Held")
        if self.held:
            self.chips(p, self.held[:6], 60, H - 34, 1.0)
        p.end()


class Overlay:
    """The socket the driver talks to, and the kinds of window."""

    def __init__(self) -> None:
        set_accent(quickmenu.tuning.load(quickmenu.tuning.CONFIG_PATH).menu_accent)
        self.panel = Panel()
        self.popup = Popup()
        self.badge = Badge()
        self.history = History()
        self.windows = {1: (self.panel, self.history)}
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
        app = QApplication.instance()
        if app is not None:
            app.screenAdded.connect(screens_changed)
            app.screenRemoved.connect(screens_changed)

    def receive(self) -> None:
        # Finding the game's monitor waits briefly for KWin; messages that arrive meanwhile
        # wait their turn rather than being handled halfway through another.
        self.notifier.setEnabled(False)
        try:
            while True:
                try:
                    data = self.sock.recv(4096)
                except (BlockingIOError, OSError):
                    return
                self.take(data)
        finally:
            self.notifier.setEnabled(True)

    def take(self, data: bytes) -> None:
        """One message from the driver or app. Anything odd is passed over: one strange
        message mustn't stop the menu working for the rest of the session."""
        try:
            m = json.loads(data)
        except (ValueError, RecursionError):
            return
        if not isinstance(m, dict):
            return
        try:
            self.handle(m)
        except Exception:  # noqa: BLE001
            import traceback
            traceback.print_exc()  # into the tray's log, for a report

    def handle(self, m: dict) -> None:
        player = m.get("player", 1)
        if type(player) is not int or not 1 <= player <= 4:
            return
        if player not in self.windows:
            panel, history = Panel(), History()
            panel.player = history.player = player
            self.windows[player] = panel, history
        panel, history = self.windows[player]
        if m.get("history") == "on":
            history.shortcut = str(m.get("shortcut") or "")[:32]
            history.on()
        elif m.get("history") == "off":
            history.off()
        elif m.get("history") == "input":
            new, held = m.get("new"), m.get("held")
            if isinstance(new, list) and isinstance(held, list):
                history.add([str(k)[:8] for k in new][:12], [str(k)[:8] for k in held][:12])
        elif m.get("menu") == "open":
            panel.shortcut = str(m.get("shortcut") or "")[:32]
            panel.open()
        elif m.get("menu") == "preview" and isinstance(m.get("look"), dict):
            panel.preview(m["look"])
        elif m.get("history") == "preview" and isinstance(m.get("look"), dict):
            history.preview(m["look"])
        elif m.get("menu") == "close":
            panel.close_menu()
        elif m.get("menu") == "nav":
            # Commit pending edits before another player edits the same profile.
            for other, _ in self.windows.values():
                if other is not panel and other.menu and other.menu.dirty:
                    other.save()
            if panel.menu and not panel.menu.dirty:
                panel.menu.cfg = quickmenu.tuning.load(panel.menu.path)
            steps = m.get("steps")
            panel.press(str(m.get("button")), steps if type(steps) is int and 1 <= steps <= 10 else 1)
        elif m.get("osd") == "volume" and isinstance(m.get("value"), int):
            value = max(0, min(tuning.PLAYBACK_MAX, m["value"]))
            suffix = " (boost)" if value > 100 else ""
            self.popup.flash(f"Volume {value}%{suffix}", value / tuning.PLAYBACK_MAX)
        elif m.get("osd") == "mic" and m.get("ptt"):
            if m.get("muted"):
                self.popup.hide()
            else:
                self.popup.flash("🎙  Talking", None, 30)  # until the button is let go
        elif m.get("osd") == "mic":
            self.popup.flash("Mic muted" if m.get("muted") else "Mic on")
        elif m.get("osd") == "text" and isinstance(m.get("text"), str):
            self.popup.flash(m["text"][:120], None, 3.0)
        elif m.get("osd") == "battery":
            level = m.get("level")
            self.badge.show_level(level if isinstance(level, int) else None)

    def close(self) -> None:
        for panel, _ in self.windows.values():
            panel.save()
        try:
            os.unlink(str(quickmenu.SOCKET))
        except OSError:
            pass


def main() -> int:
    """Run the overlay on its own. On Wayland with layer-shell-qt the windows become
    overlay-layer surfaces; otherwise, under X11 (or XWayland), windows that bypass the
    window manager. Both leave the game's keyboard focus alone."""
    mode = quickmenu.overlay_mode(os.environ,
                                  bool(ctypes.util.find_library("LayerShellQtInterface")))
    if mode == "layer-shell":
        os.environ["QT_WAYLAND_SHELL_INTEGRATION"] = "layer-shell"
    elif mode == "xcb":
        os.environ["QT_QPA_PLATFORM"] = "xcb"  # override-redirect windows never take focus
    from buff import programs
    if not programs.only_one("overlay"):
        print("Buff's quick menu is already running.", file=sys.stderr)
        return programs.ALREADY_RUNNING
    app = QApplication(sys.argv)
    app.setApplicationName("Buff overlay")
    app.setQuitOnLastWindowClosed(False)
    try:
        overlay = Overlay()
    except OSError as e:
        print(f"Buff overlay: already running ({e})", file=sys.stderr)
        return programs.ALREADY_RUNNING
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
