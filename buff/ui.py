"""Buff's app: a live test, the settings, and the advanced tools.

Run with:  python3 -m buff.ui   (installed as `buff-setup`)
The live test reads the controller's raw message directly, so it works whether
or not the driver is running, and shows every button, paddles included.
"""

from __future__ import annotations

import math
import os
import subprocess
import threading
import time
import sys
from pathlib import Path

from PySide6.QtCore import QSocketNotifier, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from buff import app as calibrate
from buff import __version__, device, profiles, status, tuning, updates
from buff import control, rumble
from buff.view import ControllerView

SERVICE = "buff"

# Names as printed on the controller: paddles P1-P4 (left to right as you hold it),
# side buttons S1 (left) and S2 (right).
EXTRA_NAMES = {
    "PADDLE_L1": "Paddle P1 (back, left outer)", "PADDLE_L2": "Paddle P2 (back, left inner)",
    "PADDLE_R1": "Paddle P3 (back, right inner)", "PADDLE_R2": "Paddle P4 (back, right outer)",
    "SAX_L": "S1 (left side)", "SAX_R": "S2 (right side)",
    "G1": "G1", "G2": "G2", "G3": "G3", "G4": "G4", "G5": "G5",
    "PROFILE": "Player button (below the SCUF button)",
}
TARGET_NAMES = [
    ("none", "Nothing"), ("A", "A"), ("B", "B"), ("X", "X"), ("Y", "Y"),
    ("LB", "Left bumper"), ("RB", "Right bumper"), ("LT", "Left trigger (full pull)"),
    ("RT", "Right trigger (full pull)"), ("LS", "Left stick click"),
    ("RS", "Right stick click"), ("DUP", "D-pad up"), ("DDOWN", "D-pad down"),
    ("DLEFT", "D-pad left"), ("DRIGHT", "D-pad right"), ("VIEW", "View"),
    ("MENU", "Menu"), ("HOME", "Guide / home"),
    ("macro:1", "Macro 1"), ("macro:2", "Macro 2"), ("macro:3", "Macro 3"),
]


def systemctl(*args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True,
                              check=False, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as e:  # no systemd here, or it's stuck
        return subprocess.CompletedProcess(args, 1, "", f"systemctl unavailable: {e}")


def battery_text(note: dict) -> str:
    """'95%', '95%, charging', or '' when unknown."""
    level = note.get("battery")
    if level is None:
        return ""
    state = {status.CHARGING: ", charging", status.FULL: ", charged"}.get(note.get("charging"), "")
    return f"{level}%{state}"


def players_text(note: dict) -> str:
    """'' with one controller; 'P1 wireless 95% · P2 cable' with several."""
    players = note.get("controllers") or []
    if len(players) < 2:
        return ""
    bits = []
    for c in players:
        bit = f"P{c['player']} {'cable' if c.get('connection') == 'wired' else 'wireless'}"
        if battery_text(c):
            bit += f" {battery_text(c)}"
        bits.append(bit)
    return " · ".join(bits)


def strangers_text(note: dict) -> str:
    """'' or a nudge about controllers Buff found but doesn't drive yet."""
    strangers = note.get("unrecognised") or []
    if not strangers:
        return ""
    names = ", ".join(s["name"] for s in strangers)
    return (f" · new controller found ({names}): Buff isn't driving it yet. "
            "Advanced → Check the button layout teaches it")


def controller_summary(note: dict) -> str:
    if not note.get("connected"):
        return " · controller off" + strangers_text(note)
    if players_text(note):
        text = f" · {len(note['controllers'])} controllers: {players_text(note)}"
    else:
        text = f" · {'cable' if note.get('connection') == 'wired' else 'wireless'}"
        if battery_text(note):
            text += f" · battery {battery_text(note)}"
        first = (note.get("controllers") or [{}])[0]
        if first.get("firmware"):
            text += f" · firmware {first['firmware']}"
    if note.get("profile"):
        text += f" · profile: {note.get('profile_name')}"
    return text + strangers_text(note)


def driver_active() -> bool:
    return systemctl("is-active", SERVICE).stdout.strip() == "active"


def driver_installed() -> bool:
    # LoadState is a fixed keyword ("loaded" / "not-found"), whatever the system language.
    return systemctl("show", "-p", "LoadState", "--value", SERVICE).stdout.strip() == "loaded"


class TestPage(QWidget):
    """The live picture: everything the controller sends, straight from the receiver."""

    def __init__(self) -> None:
        super().__init__()
        self.view = ControllerView()
        self.view.back_row = True
        self.note = QLabel()
        self.note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        col = QVBoxLayout(self)
        col.addWidget(self.view, 1)
        col.addWidget(self.note)
        self.fd: int | None = None
        self.notifier: QSocketNotifier | None = None
        self.last = b""
        timer = QTimer(self)
        timer.timeout.connect(self.connect)
        timer.start(1000)
        self.connect()

    def connect(self) -> None:
        light = status.read().get("light")
        self.view.light = QColor(light) if light else None
        if self.fd is not None:
            return
        node = device.gamepad_hidraw()
        if node is None:
            self.note.setText("Controller off or asleep: switch it on and this lights up.")
            return
        try:
            self.fd = os.open(node, os.O_RDONLY | os.O_NONBLOCK)
            self.decoder = device.decoder_for(node)
        except OSError:
            self.note.setText("Can't read the controller: run the installer so this account "
                              "is allowed to (see README).")
            return
        self.notifier = QSocketNotifier(self.fd, QSocketNotifier.Type.Read, self)
        self.notifier.activated.connect(lambda *_: self.read())
        self.note.setText("Press anything: it lights up. This shows what the controller sends, "
                          "before your settings.")

    def read(self) -> None:
        data = None
        while True:
            try:
                chunk = os.read(self.fd, 64)
            except BlockingIOError:
                break
            except OSError:
                self.drop()
                return
            if not chunk:
                break
            data = chunk
        if data is None or data == self.last:
            return
        self.last = data
        st = self.decoder.parse(data)
        if st is None:
            return
        v = self.view
        v.pressed = set(st.pressed)
        v.triggers = {"LT": st.lt / 1023, "RT": st.rt / 1023}
        v.sticks = {"LS": (st.lx / 32768, st.ly / 32768), "RS": (st.rx / 32768, st.ry / 32768)}

    def drop(self) -> None:
        if self.notifier:
            self.notifier.setEnabled(False)
            self.notifier.deleteLater()
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
        self.fd = self.notifier = None
        self.view.pressed = set()


class GameDialog(QDialog):
    """Pick an installed Steam game to make a profile for."""

    def __init__(self, taken: set[str], parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("New game profile")
        self.choice: tuple[str, str] | None = None
        running = profiles.running_appid()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search your games")
        self.list = QListWidget()
        games = profiles.steam_games()
        if running and running not in games:  # e.g. a non-Steam game added to Steam
            games = {running: f"The game running now (Steam id {running})", **games}
        for appid, name in games.items():
            if appid in taken:
                continue
            item = QListWidgetItem(name + ("   ▶ running now" if appid == running else ""))
            item.setData(Qt.ItemDataRole.UserRole, (appid, name))
            self.list.addItem(item)
            if appid == running:
                self.list.setCurrentItem(item)
        self.search.textChanged.connect(self.filter)
        self.list.itemDoubleClicked.connect(lambda _i: self.pick())
        ok = QPushButton("Make profile")
        ok.setObjectName("primary")
        ok.clicked.connect(self.pick)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(cancel)
        row.addWidget(ok)
        col = QVBoxLayout(self)
        col.addWidget(QLabel("Which game? The new profile starts as a copy of the settings "
                             "on screen."))
        col.addWidget(self.search)
        col.addWidget(self.list, 1)
        col.addLayout(row)
        self.resize(460, 520)

    def filter(self, text: str) -> None:
        for i in range(self.list.count()):
            item = self.list.item(i)
            item.setHidden(text.lower() not in item.text().lower())

    def pick(self) -> None:
        item = self.list.currentItem()
        if item and not item.isHidden():
            self.choice = item.data(Qt.ItemDataRole.UserRole)
            self.accept()


KEY_PICK = "__pick_key__"


def key_label(target: str) -> str:
    return "Key: " + target[len(tuning.KEY_PREFIX):].replace("LEFT", "Left ").replace(
        "RIGHT", "Right ").title()


class KeyDialog(QDialog):
    """Asks for one key press and remembers it as a "key:NAME" target."""

    def __init__(self, button: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Choose a key")
        self.target: str | None = None
        text = QLabel(f"Press the key that <b>{button}</b> should press.<br>"
                      "Any key works, Esc included.")
        text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cancel = QPushButton("Cancel")
        cancel.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        cancel.clicked.connect(self.reject)
        col = QVBoxLayout(self)
        col.addWidget(text)
        col.addWidget(cancel)
        self.resize(380, 140)

    def keyPressEvent(self, event) -> None:  # every key, Esc too, is a choice here
        from buff import ecodes

        name = ecodes.KEY.get(event.nativeScanCode() - 8)  # X11/Wayland: evdev code + 8
        if name and name.startswith("KEY_"):
            self.target = tuning.KEY_PREFIX + name.removeprefix("KEY_")
            self.accept()


class Slider(QWidget):
    """A slider over a real-valued range, with its value shown."""

    def __init__(self, lo: float, hi: float, fmt) -> None:
        super().__init__()
        self.lo, self.hi, self.fmt = lo, hi, fmt
        self.s = QSlider(Qt.Orientation.Horizontal)
        self.s.setRange(0, 100)
        self.label = QLabel()
        self.label.setMinimumWidth(70)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.s, 1)
        row.addWidget(self.label)
        self.s.valueChanged.connect(lambda _v: self.label.setText(self.fmt(self.value())))

    def value(self) -> float:
        return round(self.lo + (self.hi - self.lo) * self.s.value() / 100, 3)

    def set(self, v: float) -> None:
        self.s.setValue(round((v - self.lo) / (self.hi - self.lo) * 100))
        self.label.setText(self.fmt(self.value()))


def pct(v: float) -> str:
    return f"{v * 100:.0f}%"


class SettingsPage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.deadzone = Slider(0.0, 0.5, pct)
        self.outer = Slider(0.5, 1.0, pct)
        self.curve = Slider(0.3, 3.0, lambda v: "straight" if abs(v - 1) < 0.02 else f"{v:.2f}")
        self.t_start = Slider(0.0, 0.9, pct)
        self.t_end = Slider(0.1, 1.0, pct)
        self.rumble = Slider(0.0, 5.0, lambda v: "off" if v == 0 else pct(v))
        self.min_ms = Slider(0.0, 300.0, lambda v: "off" if v < 1 else f"{v:.0f} ms")
        self.keep_eco_off = QCheckBox("Keep eco mode off (eco mode silences rumble; G5 toggles it)")

        sticks = QGroupBox("Sticks")
        f = QFormLayout(sticks)
        f.addRow("Dead zone (ignore movement near the centre)", self.deadzone)
        f.addRow("Full tilt reached at", self.outer)
        f.addRow("Response curve (above 1 = finer near the centre)", self.curve)
        self.right_same = QCheckBox("Right stick uses the same settings")
        self.r_deadzone = Slider(0.0, 0.5, pct)
        self.r_outer = Slider(0.5, 1.0, pct)
        self.r_curve = Slider(0.3, 3.0, lambda v: "straight" if abs(v - 1) < 0.02 else f"{v:.2f}")
        f.addRow(self.right_same)
        self.right_rows = [("Right stick dead zone", self.r_deadzone),
                           ("Right stick full tilt at", self.r_outer),
                           ("Right stick response curve", self.r_curve)]
        for label, w in self.right_rows:
            f.addRow(label, w)
        self.sticks_form = f

        def same_changed(on: bool) -> None:
            for _, w in self.right_rows:
                f.setRowVisible(w, not on)
        self.right_same.toggled.connect(same_changed)
        trig = QGroupBox("Triggers")
        f = QFormLayout(trig)
        f.addRow("Start registering after", self.t_start)
        f.addRow("Full at", self.t_end)
        self.hair = QCheckBox("Hair triggers: the slightest pull counts as a full pull")
        f.addRow(self.hair)
        rum = QGroupBox("Rumble")
        f = QFormLayout(rum)
        f.addRow("Strength (above 100% boosts games' lighter rumbles)", self.rumble)
        f.addRow("Make short rumbles last at least (helps gunshots)", self.min_ms)
        f.addRow(self.keep_eco_off)

        self.combos: dict[str, QComboBox] = {}
        buttons = QGroupBox("Extra buttons: what each one presses")
        grid = QGridLayout(buttons)
        for i, name in enumerate(tuning.EXTRA_BUTTONS):
            combo = QComboBox()
            for key, label in TARGET_NAMES:
                combo.addItem(label, key)
            combo.insertSeparator(combo.count())
            combo.addItem("Keyboard key…", KEY_PICK)
            combo.activated.connect(lambda _i, n=name: self.picked(n))
            combo.setProperty("previous", "none")
            self.combos[name] = combo
            grid.addWidget(QLabel(EXTRA_NAMES[name]), i // 2, (i % 2) * 2)
            grid.addWidget(combo, i // 2, (i % 2) * 2 + 1)

        self.status = QLabel()
        save = QPushButton("Save")
        save.setObjectName("primary")
        save.clicked.connect(self.save)
        reset = QPushButton("Back to defaults")
        reset.clicked.connect(self.reset)
        row = QHBoxLayout()
        row.addWidget(self.status, 1)
        row.addWidget(reset)
        row.addWidget(save)

        self.profile = QComboBox()
        self.profile.activated.connect(lambda _i: self.switch_profile())
        new = QPushButton("New game profile…")
        new.clicked.connect(self.new_profile)
        self.remove = QPushButton("Delete profile")
        self.remove.clicked.connect(self.delete_profile)
        self.playing = QLabel()
        self.names: dict[str, str] = {}
        self.playing.setStyleSheet("color: #8b949e;")
        top = QHBoxLayout()
        top.addWidget(QLabel("Settings for:"))
        top.addWidget(self.profile, 1)
        top.addWidget(new)
        top.addWidget(self.remove)
        share = QPushButton("Export…")
        share.setToolTip("Save these settings to a file you can share")
        share.clicked.connect(self.export_profile)
        take = QPushButton("Import…")
        take.setToolTip("Make a game profile from a file someone shared")
        take.clicked.connect(self.import_profile)
        top.addWidget(share)
        top.addWidget(take)
        timer = QTimer(self)
        timer.timeout.connect(self.show_playing)
        timer.start(3000)

        col = QVBoxLayout(self)
        col.addLayout(top)
        col.addWidget(self.playing)
        col.addWidget(sticks)
        col.addWidget(trig)
        col.addWidget(buttons)
        col.addWidget(rum)
        col.addWidget(self.lights_box())
        col.addWidget(self.turbo_box())
        col.addWidget(self.toggle_box())
        col.addWidget(self.macros_box())
        col.addWidget(self.desktop_box())
        col.addStretch(1)
        col.addLayout(row)
        self.fill_profiles(None)
        self.show_config(tuning.load())
        self.show_playing()

    # ---- turbo, macros, desktop mode ----------------------------------------------------
    def turbo_box(self) -> QGroupBox:
        box = QGroupBox("Turbo: these buttons repeat while you hold them")
        col = QVBoxLayout(box)
        grid = QGridLayout()
        self.turbo_checks: dict[str, QCheckBox] = {}
        names = dict(TARGET_NAMES)
        for i, name in enumerate(tuning.TURBO_ABLE):
            box_ = QCheckBox(names.get(name, name).replace(" (full pull)", ""))
            self.turbo_checks[name] = box_
            grid.addWidget(box_, i // 7, i % 7)
        col.addLayout(grid)
        f = QFormLayout()
        self.turbo_rate = Slider(2, 30, lambda v: f"{v:.0f} a second")
        f.addRow("Speed", self.turbo_rate)
        col.addLayout(f)
        return box

    def toggle_box(self) -> QGroupBox:
        box = QGroupBox("Toggle: press once to hold, press again to let go")
        grid = QGridLayout(box)
        self.toggle_checks: dict[str, QCheckBox] = {}
        names = dict(TARGET_NAMES)
        for i, name in enumerate(tuning.TURBO_ABLE):
            box_ = QCheckBox(names.get(name, name).replace(" (full pull)", ""))
            self.toggle_checks[name] = box_
            grid.addWidget(box_, i // 7, i % 7)
        return box

    def macros_box(self) -> QGroupBox:
        box = QGroupBox("Macros: one press plays a series of button presses")
        f = QFormLayout(box)
        note = QLabel("Make a macro here, then choose <b>Macro 1</b>, <b>2</b> or <b>3</b> "
                      "for a paddle or other button under <i>Extra buttons</i> (near the top).")
        note.setWordWrap(True)
        note.setStyleSheet("color: #8b949e;")
        f.addRow(note)
        self.macro_texts: dict[str, str] = {m: "" for m in tuning.MACROS}
        self.macro_labels: dict[str, QLabel] = {}
        for m in tuning.MACROS:
            label = QLabel()
            label.setWordWrap(True)
            self.macro_labels[m] = label
            change = QPushButton("Edit…")
            change.clicked.connect(lambda _c=False, m=m: self.edit_macro(m))
            row = QHBoxLayout()
            row.addWidget(label, 1)
            row.addWidget(change)
            f.addRow(f"Macro {m}", row)
        return box

    def edit_macro(self, m: str) -> None:
        from buff.macro_dialog import MacroDialog

        dialog = MacroDialog(m, self.macro_texts[m], self)
        if dialog.exec():
            self.macro_texts[m] = dialog.text()
            self.show_macros()
            self.say(f"Macro {m} changed: press Save to keep it.", "#4fc3f7")

    def show_macros(self) -> None:
        from buff import macros

        for m, label in self.macro_labels.items():
            text = macros.describe(self.macro_texts[m])
            label.setText(text)
            label.setStyleSheet("color: #8b949e;" if text == "Not set" else "")

    def desktop_box(self) -> QGroupBox:
        box = QGroupBox("Shortcuts and desktop mode")
        f = QFormLayout(box)
        note = QLabel(
            "Hold the <b>Player</b> button and press: <b>G1</b> follow the running game's "
            "profile · <b>G2 / G3</b> previous / next profile · <b>G4</b> desktop mode on/off. "
            "A short buzz confirms.<br>In <b>desktop mode</b> the left stick moves the mouse, "
            "the right stick scrolls, A or RT clicks, B right-clicks, X middle-clicks, the "
            "d-pad is the arrow keys, Menu is Enter and View is Escape. Games get no input "
            "while it's on.")
        note.setWordWrap(True)
        f.addRow(note)
        self.mouse_speed = Slider(0.2, 3.0, lambda v: f"{round(v * 20) * 5}%")
        f.addRow("Pointer speed", self.mouse_speed)
        return box

    # ---- lights ---------------------------------------------------------------------
    def lights_box(self) -> QGroupBox:
        box = QGroupBox("Lights (the G-key strip)")
        f = QFormLayout(box)
        self.light_mode = QComboBox()
        for value, label in (("controller", "The controller's own lighting"),
                             ("colour", "One colour"),
                             ("player", "Player number (blue, red, green, yellow)"),
                             ("off", "Off")):
            self.light_mode.addItem(label, value)
        self.light_mode.currentIndexChanged.connect(lambda _i: self.show_light())
        self.light_colour = "#4fc3f7"
        self.colour_button = QPushButton()
        self.colour_button.clicked.connect(self.pick_colour)
        self.light_bright = Slider(0.05, 1.0, pct)
        f.addRow("Show", self.light_mode)
        f.addRow("Colour", self.colour_button)
        f.addRow("Brightness", self.light_bright)
        note = QLabel("Buff's colours put the controller in software mode while it's in use; "
                      "after 10 idle minutes it gets its own lighting back so it can sleep.")
        note.setWordWrap(True)
        note.setStyleSheet("color: #8b949e;")
        f.addRow(note)
        return box

    def show_light(self) -> None:
        own = self.light_mode.currentData() == "controller"
        self.colour_button.setEnabled(self.light_mode.currentData() == "colour")
        self.light_bright.setEnabled(self.light_mode.currentData() in ("colour", "player"))
        self.colour_button.setText(self.light_colour.upper())
        self.colour_button.setStyleSheet(
            "" if own else f"background: {self.light_colour}; color: #111; font-weight: bold;")

    def pick_colour(self) -> None:
        c = QColorDialog.getColor(QColor(self.light_colour), self, "Light colour")
        if c.isValid():
            self.light_colour = c.name()
            self.show_light()

    # ---- profiles -------------------------------------------------------------------
    def fill_profiles(self, select: str | None) -> None:
        self.profile.clear()
        self.profile.addItem("All games (default)", None)
        for appid, name in profiles.profiles().items():
            self.profile.addItem(name, appid)
        self.profile.setCurrentIndex(max(0, self.profile.findData(select)))
        self.remove.setEnabled(select is not None)

    def current_path(self):
        appid = self.profile.currentData()
        return profiles.path_for(appid) if appid else tuning.CONFIG_PATH

    def switch_profile(self) -> None:
        self.remove.setEnabled(self.profile.currentData() is not None)
        self.show_config(tuning.load(self.current_path()))
        self.say(f"Showing the settings for {self.profile.currentText()}.", "#8b949e")

    def new_profile(self) -> None:
        dialog = GameDialog(set(profiles.profiles()), self)
        if not dialog.exec() or not dialog.choice:
            return
        appid, name = dialog.choice
        profiles.save(self.gather(), appid, name)
        self.fill_profiles(appid)
        self.show_config(tuning.load(self.current_path()))
        self.say(f"Made a profile for {name}, starting from the settings shown. Change "
                 "anything, then Save. Buff switches to it whenever the game runs.", "#66bb6a")

    def delete_profile(self) -> None:
        appid, name = self.profile.currentData(), self.profile.currentText()
        if not appid:
            return
        ok = QMessageBox.question(self, "Delete profile",
                                  f"Delete the profile for {name}? The game will use the "
                                  "default settings.")
        if ok != QMessageBox.StandardButton.Yes:
            return
        profiles.delete(appid)
        self.fill_profiles(None)
        self.show_config(tuning.load())
        self.say(f"Deleted the profile for {name}.", "#8b949e")

    def export_profile(self) -> None:
        name = self.profile.currentText()
        safe = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in name).strip()
        start = os.path.join(os.path.expanduser("~"), f"{safe or 'buff'} - Buff profile.toml")
        path, _ = QFileDialog.getSaveFileName(self, "Export settings", start,
                                              "Buff settings (*.toml)")
        if not path:
            return
        tuning.save(self.gather(), Path(path))
        Path(path).write_text(f"{profiles.NAME_LINE}{name}\n" + Path(path).read_text())
        self.say(f"Exported the settings shown to {path}.", "#66bb6a")

    def import_profile(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import settings", os.path.expanduser("~"),
                                              "Buff settings (*.toml)")
        if not path:
            return
        c = tuning.load(Path(path))
        if c.problems and any(p.startswith("couldn't read") for p in c.problems):
            self.say(f"That file isn't Buff settings: {c.problems[0]}", "#eb5757")
            return
        dialog = GameDialog(set(), self)
        dialog.setWindowTitle("Which game are these settings for?")
        if not dialog.exec() or not dialog.choice:
            return
        appid, name = dialog.choice
        if appid in profiles.profiles():
            ok = QMessageBox.question(self, "Replace profile",
                                      f"{name} already has a profile. Replace it?")
            if ok != QMessageBox.StandardButton.Yes:
                return
        profiles.save(c, appid, name)
        self.fill_profiles(appid)
        self.show_config(tuning.load(self.current_path()))
        extra = f" (some settings were skipped: {'; '.join(c.problems)})" if c.problems else ""
        self.say(f"Imported as the profile for {name}.{extra}", "#66bb6a")

    def show_playing(self) -> None:
        appid = profiles.running_appid()
        if not appid:
            self.playing.setText("No Steam game running: the default settings are in use.")
            return
        have = profiles.profiles()
        if appid not in self.names:
            self.names[appid] = have.get(appid) or profiles.steam_games().get(appid, f"Steam app {appid}")
        name = have.get(appid) or self.names[appid]
        self.playing.setText(f"Playing now: {name}. " + (
            "Its profile is in use." if appid in have else
            "It has no profile, so the default settings are in use."))

    def show_config(self, c: tuning.Config) -> None:
        self.deadzone.set(c.deadzone)
        self.outer.set(c.outer)
        self.curve.set(c.curve)
        self.t_start.set(c.t_start)
        self.t_end.set(c.t_end)
        self.rumble.set(c.rumble)
        self.min_ms.set(c.min_ms)
        self.keep_eco_off.setChecked(c.keep_eco_off)
        self.light_mode.setCurrentIndex(max(0, self.light_mode.findData(c.light_mode)))
        self.light_colour = c.light_colour
        self.light_bright.set(c.light_brightness)
        self.hair.setChecked(c.hair)
        for name, box in self.turbo_checks.items():
            box.setChecked(name in c.turbo)
        self.turbo_rate.set(c.turbo_rate)
        for name, box in self.toggle_checks.items():
            box.setChecked(name in c.toggle)
        self.right_same.setChecked(c.right_same)
        for _, w in self.right_rows:
            self.sticks_form.setRowVisible(w, not c.right_same)
        self.r_deadzone.set(c.r_deadzone)
        self.r_outer.set(c.r_outer)
        self.r_curve.set(c.r_curve)
        self.macro_texts = {m: c.macros.get(m, "") for m in tuning.MACROS}
        self.show_macros()
        self.mouse_speed.set(c.mouse_speed)
        self.show_light()
        for name, combo in self.combos.items():
            self.select(combo, c.buttons.get(name, "none"))
        if c.problems:
            self.say("Your settings file had problems: " + "; ".join(c.problems), "#f2c94c")

    @staticmethod
    def select(combo: QComboBox, target: str) -> None:
        """Show a target in a button's menu, adding a "Key: …" entry if it's a key."""
        if target.startswith(tuning.KEY_PREFIX) and combo.findData(target) < 0:
            combo.insertItem(combo.count() - 1, key_label(target), target)
        combo.setCurrentIndex(max(0, combo.findData(target)))
        combo.setProperty("previous", combo.currentData())

    def picked(self, name: str) -> None:
        combo = self.combos[name]
        if combo.currentData() != KEY_PICK:
            combo.setProperty("previous", combo.currentData())
            return
        dialog = KeyDialog(EXTRA_NAMES[name], self)
        if dialog.exec() and dialog.target:
            self.select(combo, dialog.target)
        else:
            self.select(combo, combo.property("previous") or "none")

    def gather(self) -> tuning.Config:
        c = tuning.Config(deadzone=self.deadzone.value(), outer=self.outer.value(),
                          curve=self.curve.value(), t_start=self.t_start.value(),
                          t_end=self.t_end.value(), rumble=self.rumble.value(), min_ms=round(self.min_ms.value()),
                          keep_eco_off=self.keep_eco_off.isChecked(),
                          light_mode=self.light_mode.currentData(),
                          light_colour=self.light_colour,
                          light_brightness=self.light_bright.value(),
                          hair=self.hair.isChecked(),
                          turbo=[n for n, b in self.turbo_checks.items() if b.isChecked()],
                          turbo_rate=round(self.turbo_rate.value()),
                          toggle=[n for n, b in self.toggle_checks.items() if b.isChecked()],
                          right_same=self.right_same.isChecked(),
                          r_deadzone=self.r_deadzone.value(), r_outer=self.r_outer.value(),
                          r_curve=self.r_curve.value(),
                          macros=dict(self.macro_texts),
                          mouse_speed=self.mouse_speed.value())
        c.buttons = {n: combo.currentData() for n, combo in self.combos.items()}
        return c

    def save(self) -> None:
        c = self.gather()
        for m, text in c.macros.items():
            if tuning.parse_macro(text) is None:
                self.say(f"Macro {m} isn't understood: press its Edit… button to fix it.",
                         "#eb5757")
                return
        if c.t_end <= c.t_start:
            self.say("Triggers: 'Full at' must be above 'Start registering after'.", "#eb5757")
            return
        if c.outer <= c.deadzone:
            self.say("Sticks: 'Full tilt' must be above the dead zone.", "#eb5757")
            return
        appid = self.profile.currentData()
        if appid:
            profiles.save(c, appid, self.profile.currentText())
        else:
            tuning.save(c)
        running = driver_active()
        self.say("Saved. The driver uses it within a second." if running else
                 "Saved. It takes effect when the driver runs.", "#66bb6a")

    def reset(self) -> None:
        self.show_config(tuning.Config())
        self.say("Defaults shown: press Save to keep them.", "#8b949e")

    def say(self, text: str, colour: str) -> None:
        self.status.setText(text)
        self.status.setStyleSheet(f"color: {colour};")
        self.status.setWordWrap(True)


class DriftCheck(QGroupBox):
    """Measures how far each stick sits from centre when let go, and suggests a dead zone."""

    WAIT, MEASURE = 3.0, 4.0

    def __init__(self, main: QWidget) -> None:
        super().__init__("Stick drift check")
        self.main = main
        self.text = QLabel("Drift is a stick that doesn't return exactly to the centre, so a "
                           "game sees a small push you aren't making. This measures it.")
        self.text.setWordWrap(True)
        self.start_button = QPushButton("Check my sticks")
        self.start_button.clicked.connect(self.start)
        self.apply_button = QPushButton()
        self.apply_button.setVisible(False)
        self.apply_button.clicked.connect(self.apply)
        row = QHBoxLayout()
        row.addWidget(self.start_button)
        row.addWidget(self.apply_button)
        row.addStretch(1)
        col = QVBoxLayout(self)
        col.addWidget(self.text)
        col.addLayout(row)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.fd: int | None = None
        self.suggested = 0.0

    def start(self) -> None:
        node = device.gamepad_hidraw()
        if node is None:
            self.text.setText("The controller is off or asleep: switch it on and try again.")
            return
        try:
            self.fd = os.open(node, os.O_RDONLY | os.O_NONBLOCK)
            self.decoder = device.decoder_for(node)
        except OSError as e:
            self.text.setText(f"Can't read the controller ({e.strerror}).")
            return
        self.began = time.monotonic()
        self.worst = {"Left": 0.0, "Right": 0.0}
        self.samples = 0
        self.start_button.setEnabled(False)
        self.apply_button.setVisible(False)
        self.timer.start(20)

    def tick(self) -> None:
        elapsed = time.monotonic() - self.began
        data = None
        try:
            while True:
                chunk = os.read(self.fd, 64)
                if not chunk:
                    break
                data = chunk
        except BlockingIOError:
            pass
        except OSError:
            self.finish("The controller went away. Try again.")
            return
        if elapsed < self.WAIT:
            self.text.setText(f"<b>Let go of both sticks</b> and put the controller down. "
                              f"Measuring in {self.WAIT - elapsed:.0f}…")
            return
        st = self.decoder.parse(data) if data else None
        if st:
            self.samples += 1
            for side, (x, y) in (("Left", (st.lx, st.ly)), ("Right", (st.rx, st.ry))):
                self.worst[side] = max(self.worst[side], math.hypot(x, y) / 32768)
        if elapsed < self.WAIT + self.MEASURE:
            self.text.setText(f"Measuring… keep your hands off "
                              f"({self.WAIT + self.MEASURE - elapsed:.0f})")
            return
        if self.samples < 20:
            self.finish("The controller sent too little to measure. Is it switched on? Try again.")
            return
        worst = max(self.worst.values())
        self.suggested = min(0.5, math.ceil((worst + 0.01) * 100) / 100)
        result = (f"At rest, the left stick sits up to <b>{self.worst['Left']:.1%}</b> from "
                  f"centre and the right up to <b>{self.worst['Right']:.1%}</b>. ")
        if worst < 0.01:
            result += "That's excellent: no dead zone is needed."
            self.finish(result)
            return
        result += (f"A dead zone of <b>{self.suggested:.0%}</b> hides it (games apply their own "
                   "too, so you may not need any).")
        self.finish(result)
        self.apply_button.setText(f"Use a {self.suggested:.0%} dead zone for all games")
        self.apply_button.setVisible(True)

    def finish(self, text: str) -> None:
        self.timer.stop()
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        self.text.setText(text)
        self.start_button.setEnabled(True)
        self.start_button.setText("Check again")

    def apply(self) -> None:
        c = tuning.load()
        c.deadzone = self.suggested
        c.outer = max(c.outer, self.suggested + 0.1)
        tuning.save(c)
        settings = getattr(self.main, "settings", None)
        if settings and settings.profile.currentData() is None:
            settings.show_config(c)
        self.apply_button.setVisible(False)
        self.text.setText(self.text.text() + f"<br>Saved: the default settings now use a "
                          f"{self.suggested:.0%} dead zone.")


class AdvancedPage(QWidget):
    def __init__(self, main: MainWindow) -> None:
        super().__init__()
        self.main = main
        text = QLabel(
            "These tools read the controller the way Linux sees it, so the driver is paused "
            "while one is open and started again when you close it.\n\n"
            "• Check the button layout: press each control when it lights up. Teaches Buff a "
            "controller it doesn't know yet (another SCUF model, or new firmware); on one it "
            "knows, it's just a check.\n"
            "• Find hidden buttons: records what the paddles and side buttons send, for "
            "reporting a problem.")
        text.setWordWrap(True)
        b1 = QPushButton("Check the button layout")
        b1.clicked.connect(lambda: main.open_tool("map"))
        b2 = QPushButton("Find hidden buttons")
        b2.clicked.connect(lambda: main.open_tool("discover"))
        col = QVBoxLayout(self)
        col.addWidget(text)
        col.addWidget(b1)
        col.addWidget(b2)
        col.addWidget(self.rumble_box())
        col.addWidget(DriftCheck(main))
        col.addWidget(self.report_box())
        col.addWidget(self.record_box())
        col.addWidget(self.headset_box())
        check = QCheckBox("Check for new versions of Buff (once a day, asks GitHub; nothing "
                          "about you is sent)")
        check.setChecked(updates.enabled())
        check.toggled.connect(updates.set_enabled)
        col.addWidget(check)
        about = QLabel(f"Buff {__version__}")
        about.setStyleSheet("color: #8b949e;")
        main.sponsor_label = QLabel()
        main.sponsor_label.setOpenExternalLinks(True)
        main.sponsor_label.setWordWrap(True)
        main.sponsor_label.setVisible(False)  # shown once the project has Sponsors set up
        col.addWidget(main.sponsor_label)
        col.addWidget(about)
        col.addStretch(1)

    def report_box(self) -> QGroupBox:
        box = QGroupBox("Report a problem or a new controller")
        col = QVBoxLayout(box)
        text = QLabel("Copies what Buff sees (the controller's ids, firmware, how it "
                      "describes its buttons, a few sample messages and the driver's log; "
                      "nothing personal) so you can paste it into an issue on Buff's GitHub "
                      "page. Switch the controller on first.")
        text.setWordWrap(True)
        self.report_note = QLabel()
        self.report_note.setWordWrap(True)
        button = QPushButton("Copy a report")
        button.clicked.connect(self.copy_report)
        row = QHBoxLayout()
        row.addWidget(button)
        row.addWidget(self.report_note, 1)
        col.addWidget(text)
        col.addLayout(row)
        return box

    def headset_box(self) -> QGroupBox:
        from buff import headset

        box = QGroupBox("Headset volume")
        col = QVBoxLayout(box)
        text = QLabel(
            "With headphones in the controller, Linux's 100% only reaches about half of "
            "what they can do. This lets the volume slider go all the way. Switching it "
            "on or off restarts the computer's sound for a second, so not mid-game.")
        text.setWordWrap(True)
        check = QCheckBox("Full headset volume")
        check.setChecked(headset.enabled())
        note = QLabel()

        def toggled(on: bool) -> None:
            try:
                headset.enable() if on else headset.disable()
                note.setText("On. Set the headset's volume as usual." if on else "Off.")
            except OSError as e:
                note.setText(f"Couldn't change it: {e}")
        check.toggled.connect(toggled)
        col.addWidget(text)
        col.addWidget(check)
        col.addWidget(note)
        return box

    def record_box(self) -> QGroupBox:
        box = QGroupBox("Record the problem")
        col = QVBoxLayout(box)
        text = QLabel(
            "For a problem that's hard to describe: press Record, then make the problem "
            "happen (in a game or on the desktop) within 30 seconds. Buff writes down what "
            "the controller sent, what it passed to games and what it decided, then saves "
            "one file with that, this report, your Buff settings and recent logs. Drag the "
            "file into your GitHub issue. Nothing is sent anywhere by Buff.")
        text.setWordWrap(True)
        self.record_button = QPushButton("Record 30 seconds")
        self.record_button.clicked.connect(self.start_problem_record)
        self.record_note = QLabel()
        self.record_note.setWordWrap(True)
        row = QHBoxLayout()
        row.addWidget(self.record_button)
        row.addWidget(self.record_note, 1)
        col.addWidget(text)
        col.addLayout(row)
        self.record_timer = QTimer(self)
        self.record_timer.timeout.connect(self.tick_problem_record)
        return box

    def start_problem_record(self) -> None:
        from buff import capture

        if not driver_active():
            self.record_note.setText("The driver isn't running: start it (top right) first.")
            return
        self.record_until = time.time() + 30
        try:
            with open(capture.START_PATH, "w") as f:
                f.write(str(self.record_until))
        except OSError as e:
            self.record_note.setText(f"Couldn't start: {e.strerror}")
            return
        self.record_button.setEnabled(False)
        self.record_timer.start(500)
        self.tick_problem_record()

    def tick_problem_record(self) -> None:
        from buff import diagnose

        left = self.record_until - time.time()
        if left > -1.5:  # give the driver a moment to finish the file
            self.record_note.setText(f"Recording… make the problem happen now "
                                     f"({max(0, left):.0f} s left)")
            return
        self.record_timer.stop()
        self.record_note.setText("Saving…")
        QApplication.processEvents()
        try:
            path = diagnose.bundle()
            self.record_note.setText(f"Saved <b>{path}</b>. Drag it into your GitHub issue "
                                     "(it holds your Buff settings and logs; nothing else).")
        except OSError as e:
            self.record_note.setText(f"Couldn't save: {e}")
        self.record_button.setEnabled(True)

    def copy_report(self) -> None:
        from buff import diagnose

        self.report_note.setText("Gathering…")
        QApplication.processEvents()
        text = diagnose.report()
        QApplication.clipboard().setText(text)
        path = os.path.join(os.path.expanduser("~"), "buff-report.md")
        try:
            with open(path, "w") as f:
                f.write(text + "\n")
            where = f" and saved to {path}"
        except OSError:
            where = ""
        self.report_note.setText(f"Copied{where}. Paste it into a new issue on GitHub.")

    def rumble_box(self) -> QGroupBox:
        box = QGroupBox("Rumble")
        col = QVBoxLayout(box)
        intro = QLabel("A half-second test buzz. The heavy motor is the deep rumble, the light "
                       "one the fine buzz. Nothing buzzes while the controller's eco mode is "
                       "on: G5 toggles it, and Buff switches it back off unless you untick "
                       "that in Settings.")
        intro.setWordWrap(True)
        col.addWidget(intro)
        row = QHBoxLayout()
        for label, heavy, light in (("Heavy motor", 160, 0), ("Light motor", 0, 160),
                                    ("Both", 160, 160)):
            b = QPushButton(label)
            b.clicked.connect(lambda _c=False, h=heavy, li=light: self.buzz(h, li))
            row.addWidget(b)
        eco = QPushButton("Check eco mode")
        eco.clicked.connect(self.check_eco)
        row.addWidget(eco)
        col.addLayout(row)
        self.rumble_note = QLabel()
        self.rumble_note.setWordWrap(True)
        col.addWidget(self.rumble_note)
        return box

    def buzz(self, heavy: int, light: int) -> None:
        node = device.gamepad_hidraw()
        if node is None:
            self.rumble_note.setText("Switch the controller on first.")
            return
        try:
            rumble.buzz(node, heavy, light, 0.5)
            self.rumble_note.setText("Sent. Felt nothing? Check eco mode.")
        except OSError as e:
            self.rumble_note.setText(f"Couldn't send it: {e}")

    def check_eco(self) -> None:
        node = device.gamepad_hidraw()
        cmd_node = node and device.command_hidraw(node)
        if not cmd_node:
            self.rumble_note.setText("Switch the controller on first.")
            return
        try:
            c = control.Commands(cmd_node, control.LINK[device.connection(node)])
            try:
                if c.eco_on():
                    c.turn_eco_off()
                    self.rumble_note.setText("Eco mode was on, which silences rumble. "
                                             "Switched it off.")
                else:
                    self.rumble_note.setText("Eco mode is off: rumble is free to work.")
            finally:
                c.close()
        except (OSError, control.CommandError) as e:
            self.rumble_note.setText(f"Couldn't check: {e}")


class ToolWindow(calibrate.Window):
    """The older calibration window, which hands the driver back when it closes."""

    def __init__(self, on_close) -> None:
        super().__init__()
        self.on_close = on_close

    def closeEvent(self, event) -> None:
        self.drop_device()
        self.on_close()
        super().closeEvent(event)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Buff")
        self.resize(1040, 900)
        self.driver_label = QLabel()
        self.driver_button = QPushButton()
        self.driver_button.clicked.connect(self.toggle_driver)
        top = QHBoxLayout()
        top.addWidget(self.driver_label, 1)
        top.addWidget(self.driver_button)
        tabs = QTabWidget()
        self.test = TestPage()
        tabs.addTab(self.test, "Test")
        self.settings = SettingsPage()
        scroll = QScrollArea()  # the settings outgrow small screens
        scroll.setWidget(self.settings)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        tabs.addTab(scroll, "Settings")
        tabs.addTab(AdvancedPage(self), "Advanced")
        self.update_label = QLabel()
        self.update_label.setOpenExternalLinks(True)
        self.update_label.setVisible(False)
        self.update_label.setStyleSheet("color: #4fc3f7;")
        col = QVBoxLayout()
        col.addLayout(top)
        col.addWidget(self.update_label)
        col.addWidget(tabs, 1)
        root = QWidget()
        root.setLayout(col)
        self.setCentralWidget(root)
        self.tool: ToolWindow | None = None
        self.resume_driver = False
        timer = QTimer(self)
        timer.timeout.connect(self.show_driver)
        timer.start(2000)
        self.show_driver()
        self.newer: list[str] = []
        self.sponsor: list[str] = []

        def look() -> None:
            self.newer.append(updates.latest() or "")
            self.sponsor.append(updates.sponsor_page() or "")
        threading.Thread(target=look, daemon=True).start()
        QTimer.singleShot(8000, self.show_update)

    def show_update(self) -> None:
        page = self.sponsor[0] if self.sponsor else ""
        if page:
            self.sponsor_label.setText(
                f"Buff is free and made in spare time. If it's useful to you, you can "
                f"<a style='color:#4fc3f7' href='{page}'>support it on GitHub Sponsors</a>.")
            self.sponsor_label.setVisible(True)
        tag = self.newer[0] if self.newer else ""
        if tag:
            self.update_label.setText(
                f"A new version of Buff is out ({tag}; you have {__version__}): "
                f"<a style='color:#4fc3f7' href='{updates.PAGE}'>see what's new</a>, then "
                "get it and run install.sh again. Your settings are kept.")
            self.update_label.setVisible(True)

    def show_driver(self) -> None:
        if not driver_installed():
            self.driver_label.setText("<span style='color:#f2c94c'>●</span> Driver not installed "
                                      "(run install.sh)")
            self.driver_button.setVisible(False)
            return
        on = driver_active()
        self.driver_label.setText(
            "<span style='color:#66bb6a'>●</span> Driver running: games see a standard Xbox pad"
            + controller_summary(status.read())
            if on else "<span style='color:#8b949e'>●</span> Driver stopped: games see the "
            "controller as Linux does")
        self.driver_button.setText("Stop driver" if on else "Start driver")
        self.driver_button.setVisible(True)

    def toggle_driver(self) -> None:
        r = systemctl("stop" if driver_active() else "start", SERVICE)
        if r.returncode:
            QMessageBox.warning(self, "Buff", r.stderr or "systemctl failed")
        self.show_driver()

    def open_tool(self, which: str) -> None:
        if self.tool is not None:
            self.tool.raise_()
            return
        self.resume_driver = driver_active()
        if self.resume_driver:
            systemctl("stop", SERVICE)
        self.tool = ToolWindow(self.tool_closed)
        if which == "map":
            self.tool.on_restart()
        self.tool.show()
        if which == "discover":
            QTimer.singleShot(300, self.tool.start_discover)
        self.show_driver()

    def tool_closed(self) -> None:
        self.tool = None
        if self.resume_driver:
            systemctl("start", SERVICE)
        self.show_driver()

    def closeEvent(self, event) -> None:
        if self.tool is not None:
            self.tool.close()
        super().closeEvent(event)


def main() -> int:
    from buff import diagnose
    diagnose.install_crash_log()
    application = QApplication(sys.argv)
    application.setApplicationName("Buff")
    application.setDesktopFileName("buff")
    application.setStyleSheet(calibrate.STYLE + """
QTabWidget::pane { border: 1px solid #2b2f36; }
QTabBar::tab { background: #1d2025; padding: 8px 18px; }
QTabBar::tab:selected { background: #2b2f36; }
QGroupBox { border: 1px solid #2b2f36; border-radius: 8px; margin-top: 14px; padding: 10px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; color: #8b949e; }
QComboBox { background: #2b2f36; border: 1px solid #454b55; border-radius: 6px; padding: 4px 8px; }
""")
    w = MainWindow()
    w.show()
    return application.exec()


if __name__ == "__main__":
    sys.exit(main())
