"""How the app looks: one place for every colour, and the person's appearance choices.

The choices live in ~/.config/buff/appearance.toml (app only: the driver never reads
it). `T` always holds the colours in use, so code says `T.good` rather than a colour,
and a change of theme shows straight away.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

CONF = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "buff"
PATH = CONF / "appearance.json"
WINDOW_PATH = CONF / "window.json"

THEMES = {"system": "Follow the system", "dark": "Dark", "light": "Light"}
ACCENTS = {  # name: colour
    "Sky": "#4fc3f7", "Mint": "#4dd0a1", "Violet": "#9d8cff", "Rose": "#f06292",
    "Amber": "#ffb300", "Orange": "#ff7043",
}
SIZES = {"normal": ("Normal", 1.0), "large": ("Large", 1.2), "larger": ("Larger", 1.4)}
RINGS = {"Orange": "#f07a2a", "Red": "#e53935", "Blue": "#1e88e5", "Green": "#43a047",
         "White": "#e8e8e8", "Black": "#1b1b1b"}


@dataclass
class Shell:
    """The controller picture's own colours (its body, whatever the app's theme)."""
    name: str
    top: str
    bottom: str
    edge: str
    part: str  # buttons, bumpers, triggers
    part_edge: str
    recess: str  # d-pad well, grille, stick wells
    face: str  # face buttons
    letter: str
    ink: str  # labels on parts


SHELLS = {
    "black": Shell("Black", "#3a3f47", "#1d2025", "#4a505a", "#2b2f36", "#59606b",
                   "#15171b", "#16181c", "#9aa0a6", "#8b949e"),
    "steel": Shell("Steel gray", "#7a8089", "#4c5159", "#8d939c", "#3b4048", "#6d737c",
                   "#2a2e34", "#1c1e22", "#a5abb3", "#b5bbc3"),
    "white": Shell("White", "#f1f2f4", "#c8ccd2", "#a9aeb6", "#dfe2e6", "#9aa0a8",
                   "#b9bec5", "#e9ebee", "#5b616a", "#4b515a"),
    "red": Shell("Red", "#9b2f2f", "#5c1b1b", "#b04444", "#3a2224", "#7a4a4c",
                 "#2b1517", "#1d1012", "#c9a0a0", "#d0b0b0"),
    "blue": Shell("Blue", "#33507a", "#1b2c47", "#47638c", "#24324a", "#4f6280",
                  "#121c2c", "#121a26", "#a6b4c9", "#b2bfd2"),
}


@dataclass
class Palette:
    dark: bool
    bg: str
    panel: str  # tabs, group frames, fields
    field: str
    border: str
    border_strong: str
    hover: str
    text: str
    muted: str
    disabled: str
    accent: str
    accent_strong: str  # the Save button
    on_accent: str
    good: str
    warn: str
    bad: str
    pressed: str  # a control pressed, in the picture
    pressed_ink: str


def _mix(a: str, b: str, t: float) -> str:
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


def _lum(c: str) -> float:
    r, g, b = (int(c[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def palette(dark: bool, accent: str) -> Palette:
    if dark:
        return Palette(True, "#10141c", "#191f2a", "#222b39", "#2a3445", "#3c4a5f",
                       "#303c4e", "#edf2fb", "#a6b4c8", "#758297", accent,
                       _mix(accent, "#000000", 0.45), "#ffffff",
                       "#66bb6a", "#f2c94c", "#eb5757", "#ffffff", "#111111")
    return Palette(False, "#f6f7f9", "#eceef1", "#ffffff", "#d5d9df", "#b5bbc4",
                   "#e2e5e9", "#1f2328", "#5f6670", "#a3a9b1", _mix(accent, "#000000", 0.45),
                   _mix(accent, "#000000", 0.52), "#ffffff",
                   "#2e7d32", "#9a6b00", "#c62828", "#1f2328", "#ffffff")


@dataclass
class Appearance:
    theme: str = "system"
    accent: str = "#4fc3f7"
    shell: str = "black"
    ring: str = "auto"
    size: str = "normal"

    @classmethod
    def load(cls, path: Path = PATH) -> Appearance:
        a = cls()
        from buff.files import read_json
        raw = read_json(path)
        if raw.get("theme") in THEMES:
            a.theme = raw["theme"]
        if raw.get("shell") in SHELLS:
            a.shell = raw["shell"]
        if raw.get("size") in SIZES:
            a.size = raw["size"]
        for key in ("accent", "ring"):
            v = raw.get(key)
            if isinstance(v, str) and len(v) == 7 and v.startswith("#"):
                try:
                    int(v[1:], 16)
                    setattr(a, key, v.lower())
                except ValueError:
                    pass
        return a

    def save(self, path: Path = PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=1))


@dataclass
class Current:
    """What's in use now: the palette's colours as attributes (T.good, T.accent...)."""
    look: Appearance = field(default_factory=Appearance)
    p: Palette = field(default_factory=lambda: palette(True, "#4fc3f7"))
    shell: Shell = field(default_factory=lambda: SHELLS["black"])

    def __getattr__(self, name: str):
        # only called for names not found normally: the palette's colours
        return getattr(self.__dict__["p"], name)

    @property
    def scale(self) -> float:
        return SIZES[self.look.size][1]


T = Current()


def system_is_dark() -> bool:
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication
        scheme = QGuiApplication.styleHints().colorScheme()
        if scheme == Qt.ColorScheme.Light:
            return False
        if scheme == Qt.ColorScheme.Dark:
            return True
    except Exception:  # noqa: BLE001 - no app yet, or an old Qt
        pass
    return True  # Buff's original look


def use(look: Appearance) -> None:
    dark = system_is_dark() if look.theme == "system" else look.theme == "dark"
    T.look = look
    T.p = palette(dark, look.accent)
    T.shell = SHELLS.get(look.shell, SHELLS["black"])


def stylesheet() -> str:
    p, k = T.p, T.scale
    on_accent = "#111111" if _lum(p.accent) > 0.6 and not p.dark else p.on_accent
    return f"""
QWidget {{ background: {p.bg}; color: {p.text}; font-size: {round(10 * k)}pt; }}
QToolTip {{ background: {p.field}; color: {p.text}; border: 1px solid {p.border_strong};
            padding: 4px; }}
QCheckBox::indicator {{ width: {round(16 * k)}px; height: {round(16 * k)}px;
    border: 2px solid {p.border_strong}; border-radius: 4px; background: {p.panel}; }}
QCheckBox::indicator:checked {{ background: {p.accent}; border-color: {p.accent}; }}
QCheckBox::indicator:disabled {{ border-color: {p.border}; }}
QPushButton {{ background: {p.field}; border: 1px solid {p.border_strong}; border-radius: 8px;
              padding: 8px 16px; }}
QPushButton:hover {{ background: {p.hover}; border-color: {p.accent}; }}
QPushButton:checked {{ border-color: {p.accent}; color: {p.accent}; }}
QPushButton:pressed {{ background: {p.panel}; }}
QPushButton:focus, QComboBox:focus, QLineEdit:focus, QDoubleSpinBox:focus {{ border-color: {p.accent}; }}
QPushButton::menu-indicator {{ subcontrol-position: center right; right: 4px; }}
QMenu {{ background: {p.panel}; border: 1px solid {p.border_strong}; padding: 5px; }}
QMenu::item {{ padding: 8px 24px 8px 12px; border-radius: 5px; }}
QMenu::item:selected {{ background: {p.hover}; }}
QMenu::item:disabled {{ color: {p.disabled}; }}
QMenu::separator {{ height: 1px; background: {p.border}; margin: 4px; }}
QLabel#connection {{ border: 1px solid {p.border_strong}; border-radius: 10px;
    padding: 1px 9px; background: {p.panel}; color: {p.accent}; font-weight: 600; }}
QLabel#brand {{ font-size: {round(17*k)}pt; font-weight: 700; }}
QTabWidget#mainTabs::pane {{ border: none; border-top: 1px solid {p.border}; }}
QTabBar#mainNav::tab {{ background: transparent; border-bottom: 3px solid transparent;
    padding: 9px 16px; margin-right: 5px; font-weight: 600; color: {p.muted}; }}
QTabBar#mainNav::tab:hover {{ background: {p.panel}; color: {p.text}; }}
QTabBar#mainNav::tab:selected {{ color: {p.accent}; border-bottom-color: {p.accent}; }}
QFrame#playerStatus, QFrame#meters {{ border: 1px solid {p.border}; background: {p.panel}; border-radius: 12px; }}
QFrame#playerStatus QLabel, QFrame#meters QLabel {{ background: transparent; }}
QLabel#meterValue {{ font-family: monospace; font-size: {round(11*k)}pt; font-weight: 600; }}
QPushButton#primary {{ background: {p.accent_strong}; border-color: {p.accent};
                       color: {on_accent}; font-weight: 600; }}
QPushButton:disabled {{ color: {p.disabled}; }}
QPushButton#primary:disabled {{ background: {p.panel}; border-color: {p.border}; color: {p.disabled}; }}
QProgressBar {{ background: {p.field}; border: none; border-radius: 4px; height: 8px; }}
QProgressBar::chunk {{ background: {p.accent}; border-radius: 4px; }}
QTabWidget::pane {{ border: 1px solid {p.border}; border-radius: 6px; }}
QTabBar::tab {{ background: {p.panel}; padding: 8px 18px; border-top-left-radius: 6px;
               border-top-right-radius: 6px; margin-right: 2px; }}
QTabBar::tab:selected {{ background: {p.field}; color: {p.text}; }}
QTabBar::tab:!selected {{ color: {p.muted}; }}
QGroupBox {{ border: 1px solid {p.border}; border-radius: 8px; margin-top: 14px;
            padding: 12px 10px 10px 10px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; color: {p.text};
    padding: 0 5px; font-weight: 600; }}
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox {{ background: {p.field}; border: 1px solid {p.border_strong};
    border-radius: 6px; padding: 4px 8px; }}
QComboBox QAbstractItemView {{ background: {p.field}; selection-background-color: {p.accent_strong};
    selection-color: {on_accent}; }}
QListWidget {{ background: {p.panel}; border: 1px solid {p.border}; border-radius: 8px;
              padding: 4px; outline: 0; }}
QListWidget::item {{ padding: 8px 10px; border-radius: 6px; }}
QListWidget::item:selected {{ background: {_mix(p.panel, p.accent, .14)}; color: {p.accent};
                              border-left: 3px solid {p.accent}; }}
QListWidget#nav::item:hover {{ background: {p.hover}; }}
QListWidget#nav::item:disabled {{ color: {p.muted}; }}
QListWidget#nav::item {{ padding: 7px 9px; }}
QSlider::groove:horizontal {{ height: 4px; background: {p.border}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {p.accent}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {p.field}; border: 2px solid {p.accent};
    width: {round(12 * k)}px; margin: -{round(6 * k)}px 0;
    border-radius: {round(7 * k)}px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; }}
QScrollBar::handle:vertical {{ background: {p.border_strong}; border-radius: 5px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QLabel[role="muted"] {{ color: {p.muted}; }}
QLabel[role="accent"] {{ color: {p.accent}; }}
QLabel[role="heading"] {{ font-size: {round(13 * k)}pt; font-weight: 600; }}
QFrame#savebar {{ background: {p.panel}; border-top: 1px solid {p.border}; }}
QFrame#savebar QLabel {{ background: transparent; }}
QFrame#savebar[dirty="true"] {{ border-top: 2px solid {p.warn}; }}
"""


def apply(app=None) -> None:
    """Restyle the running app with the current choices."""
    from PySide6.QtWidgets import QApplication
    app = app or QApplication.instance()
    if app is None:
        return
    app.setStyleSheet(stylesheet())
    for w in app.allWidgets():
        w.update()


def start(app) -> None:
    use(Appearance.load())
    apply(app)
    try:  # follow the system's light/dark switch while open
        app.styleHints().colorSchemeChanged.connect(
            lambda *_: (use(T.look), apply(app)) if T.look.theme == "system" else None)
    except AttributeError:
        pass


def dot(colour: str) -> str:
    return f"<span style='color:{colour}'>●</span>"


def link(href: str, text: str) -> str:
    return f"<a style='color:{T.accent}' href='{href}'>{text}</a>"


def muted(widget):
    widget.setProperty("role", "muted")
    return widget
