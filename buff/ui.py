"""Buff's app: a live test, the settings, and the advanced tools.

Run with:  python3 -m buff.ui   (installed as `buff-setup`)
The live test reads the controller's raw message directly, so it works whether
or not the driver is running, and shows every button, paddles included.
"""

from __future__ import annotations

import json
import math
import copy
import os
import re
import shlex
import shutil
import subprocess
import threading
import time
import sys
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QProcess, QSocketNotifier, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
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
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTabWidget,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from buff import app as calibrate
from buff import __version__, caps, device, pins, profiles, status, tuning, updates
from buff import control, livefeed, presets, rumble
from buff.view import ControllerView
from buff import theme
from buff.theme import T

SERVICE = "buff"

# Names as printed on the controller: paddles P1-P4 (left to right as you hold it),
# side buttons S1 (left) and S2 (right).
EXTRA_NAMES = {
    "PADDLE_L1": "Paddle P1 (back, left outer)", "PADDLE_L2": "Paddle P2 (back, left inner)",
    "PADDLE_R1": "Paddle P3 (back, right inner)", "PADDLE_R2": "Paddle P4 (back, right outer)",
    "SAX_L": "S1 (left side)", "SAX_R": "S2 (right side)",
    "G1": "G1", "G2": "G2", "G3": "G3", "G4": "G4", "G5": "G5",
    tuning.AUTO_MENU: "Automatic (per controller)",

    "PROFILE": "Player button (below the SCUF button)",
}
MAIN_NAMES = {
    "A": "A", "B": "B", "X": "X", "Y": "Y", "LB": "Left bumper", "RB": "Right bumper",
    "VIEW": "View", "MENU": "Menu", "HOME": "SCUF button", "LS": "Left stick click",
    "RS": "Right stick click", "DUP": "D-pad up", "DDOWN": "D-pad down",
    "DLEFT": "D-pad left", "DRIGHT": "D-pad right",
}
ALL_NAMES = {**MAIN_NAMES, **EXTRA_NAMES}


def main_name(name: str) -> str:
    return MAIN_NAMES.get(name, name)


def model_name(ids: str) -> str:
    """A SCUF model's name from its "vendor:product"."""
    try:
        vendor, product = (int(part, 16) for part in ids.split(":"))
    except (ValueError, AttributeError):
        return ids
    model = device.MODELS.get((vendor, product))
    return model.name if model else "SCUF controller"


def is_scuf_ids(ids: str) -> bool:
    """A "vendor:product" Buff drives (an older Buff also remembered other makes)."""
    try:
        vendor, product = (int(part, 16) for part in ids.split(":"))
    except (ValueError, AttributeError):
        return False
    return vendor in device.VENDORS


SAME = "__same__"
TARGET_NAMES = tuning.TARGET_NAMES


ICON = os.path.join(os.path.dirname(__file__), "icon.svg")


def systemctl(*args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True,
                              check=False, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as e:  # no systemd here, or it's stuck
        return subprocess.CompletedProcess(args, 1, "", f"systemctl unavailable: {e}")


def battery_text(note: dict) -> str:
    """'95%', '95%, charging', or '' when unknown."""
    from buff import battery
    level = note.get("battery")
    if level is None:
        return ""
    entry = note if "power" in note or "hours_left" in note else (note.get("controllers") or [note])[0]
    kind = battery.state_of(entry)[0]
    state = {battery.CHARGING: ", charging", battery.FULL: ", charged",
             battery.PROBLEM: ", charging problem"}.get(kind, "")
    if kind == battery.DRAINING and entry.get("hours_left"):
        state = ", " + battery.describe(entry["hours_left"])
    return f"{level}%{state}"


def connection_word(c: dict) -> str:
    return "Wired" if c.get("connection") == "wired" else "Wireless"


def connection_text(note: dict) -> str:
    """The label at the top: 'Wired', 'Wireless', or with several 'P1 Wired · P2 Wireless';
    '' with no controller."""
    if not note.get("connected"):
        return ""
    players = note.get("controllers") or [note]
    if len(players) < 2:
        return connection_word(players[0])
    return " · ".join(f"P{c.get('player', i + 1)} {connection_word(c)}"
                      for i, c in enumerate(players))


def players_text(note: dict, connection: bool = True) -> str:
    """'' with one controller; 'P1 wireless 95% · P2 wired' with several (without
    the connection: 'P1 95% · P2', for the app, whose label at the top says it)."""
    players = note.get("controllers") or []
    if len(players) < 2:
        return ""
    bits = []
    for c in players:
        bit = f"P{c['player']}" + (f" {connection_word(c).lower()}" if connection else "")
        if battery_text(c):
            bit += f" {battery_text(c)}"
        if c.get("signal"):
            bit += f" {c['signal']['words']} signal"
        bits.append(bit)
    return " · ".join(bits)


def strangers_text(note: dict) -> str:
    """'' or a nudge about controllers Buff found but doesn't drive yet."""
    strangers = [s for s in note.get("unrecognised") or [] if s.get("how") not in ("ask", "left")]
    if not strangers:
        return ""
    names = ", ".join(s["name"] for s in strangers)
    return (f" · new controller found ({names}): Buff isn't driving it yet. "
            "Tools → Check the button layout teaches it")


def controller_summary(note: dict) -> str:
    if not note.get("connected"):
        return " · controller off" + strangers_text(note)
    if players_text(note):
        text = f" · {len(note['controllers'])} controllers"
        if any(battery_text(c) for c in note["controllers"]):
            text += ": " + players_text(note, connection=False)
    else:
        text = ""  # wired or wireless: the label at the start of the bar says; the
        # firmware is in the line's tooltip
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
        self.note.setWordWrap(True)
        self.note.setProperty("role", "muted")
        self.preview = QCheckBox("Compare tuned output")
        self.preview.setToolTip("Preview the active profile’s stick and trigger tuning. "
                                "Rings and lines show the adjusted positions before macros.")
        self.preview.setChecked(True)
        self.last_state = None
        self.preview.toggled.connect(self.refresh_preview)
        # With two or more controllers on: which one the picture shows
        self.pick = QComboBox()
        self.pick.currentIndexChanged.connect(lambda _i: self.picked_other())
        self.pick_row = QWidget()
        top = QHBoxLayout(self.pick_row)
        top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(self.pick)
        self.assign = QPushButton("Assign player")
        self.assign_menu = QMenu(self.assign)
        self.assign.setMenu(self.assign_menu)
        self.assign_menu.aboutToShow.connect(self.assignment_choices)
        top.addWidget(self.assign)
        top.addStretch(1)
        top.addWidget(self.preview)
        self.check_sticks = QPushButton("Check drift")
        self.check_sticks.setToolTip("Measure stick drift and travel in 15 seconds. Nothing is saved automatically.")
        top.addSpacing(10)
        top.addWidget(self.check_sticks)
        self.pick_row.hide()
        self.pick_items: list = []
        self.fallback: dict | None = None  # with none on: the controller seen last
        self.mirrors: list[ControllerView] = []  # other pictures of it (the Appearance tab's)
        col = QVBoxLayout(self)
        col.addWidget(self.pick_row)
        self.summary = QLabel()
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        col.addWidget(self.summary)
        col.addWidget(self.view, 1)
        self.meters = QFrame()
        self.meters.setObjectName("meters")
        grid = QGridLayout(self.meters)
        grid.setContentsMargins(16, 10, 16, 10)
        grid.setVerticalSpacing(5)
        self.values = {}
        self.tuned = []
        for i, title in enumerate(("Left stick", "Right stick", "Left trigger", "Right trigger"), 1):
            heading = QLabel(title)
            heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
            heading.setToolTip("Distance from center. Leave the stick untouched to check drift."
                               if i < 3 else "Percentage of the full trigger pull.")
            grid.addWidget(heading, 0, i)
            grid.setColumnStretch(i, 1)
        for row, name in enumerate(("Raw", "Tuned"), 1):
            label = QLabel(name)
            label.setProperty("role", "accent" if row == 2 else "muted")
            grid.addWidget(label, row, 0)
            if row == 2:
                self.tuned.append(label)
            for i, key in enumerate(("LS", "RS", "LT", "RT"), 1):
                value = QLabel("—")
                value.setAlignment(Qt.AlignmentFlag.AlignCenter)
                value.setObjectName("meterValue")
                if row == 2:
                    value.setProperty("role", "accent")
                    self.tuned.append(value)
                grid.addWidget(value, row, i)
                self.values[row, key] = value
        col.addWidget(self.meters)
        col.addWidget(self.note)
        readings = QTimer(self)
        readings.timeout.connect(self.update_readings)
        readings.start(80)
        self.cfg_cache: tuple[float, object, tuning.Config] | None = None
        self.fd: int | None = None
        self.notifier: QSocketNotifier | None = None
        self.live: livefeed.Listener | None = None
        self.last = b""
        timer = QTimer(self)
        timer.timeout.connect(self.connect)
        timer.start(1000)
        self.connect()

    def settings_in_use(self) -> tuning.Config:
        """The settings the driver uses now (a game's profile or the default), re-read
        every two seconds so a Save shows straight away."""
        now = time.monotonic()
        if self.cfg_cache and now - self.cfg_cache[0] < 2:
            return self.cfg_cache[2]
        note = status.read()
        c = self.chosen(self.controllers(note))
        pinned = pins.controller_pin(c.get("ids", ""), c.get("instance")) if c else None
        profile = (pinned if pinned and profiles.is_id(pinned) and profiles.path_for(pinned).exists()
                   else note.get("profile"))
        path = profiles.path_for(profile) if profile else tuning.CONFIG_PATH
        try:
            cfg = tuning.load(path) if path.exists() else tuning.Config()
        except OSError:
            cfg = tuning.Config()
        self.cfg_cache = (now, path, cfg)
        return cfg

    # -- which controller to show ------------------------------------------------------------
    @staticmethod
    def controllers(note: dict) -> list[dict]:
        return [c for c in note.get("controllers") or [] if isinstance(c, dict)
                and isinstance(c.get("player"), int) and c.get("connection")]

    def chosen(self, cs: list[dict]) -> dict | None:
        want = self.pick.currentData()
        return next((c for c in cs if c["player"] == want), cs[0] if cs else None)

    def refresh_pick(self, cs: list[dict]) -> None:
        """The controllers on now to choose from, then the ones seen before that are off,
        greyed."""
        self.connected_players = cs
        self.assign.setEnabled(any(c.get("binding") for c in cs))
        caps.note_seen(cs)
        items = [(c["player"], f"Player {c['player']}: {c.get('name') or 'Controller'}")
                 for c in cs]
        here = {c.get("ids") for c in cs}
        for ids, known in sorted(caps.seen().items(), key=lambda kv: kv[1]["name"]):
            if ids not in here and is_scuf_ids(ids):
                items.append((None, f"{known['name']}: off"))
        if items != self.pick_items:
            self.pick_items = items
            keep = self.pick.currentData()
            self.pick.blockSignals(True)
            self.pick.clear()
            for i, (player, label) in enumerate(items):
                self.pick.addItem(label, player)
                if player is None:  # off: shown, not choosable
                    self.pick.model().item(i).setEnabled(False)
            at = self.pick.findData(keep) if keep is not None else -1
            self.pick.setCurrentIndex(at if at >= 0 else (0 if cs else -1))
            self.pick.blockSignals(False)
        self.pick_row.setVisible(bool(items))
        self.check_sticks.setEnabled(bool(cs))

    def dress(self, c: dict | None = None) -> None:
        """Redraw the picture (and its copies on other tabs)."""
        for v in (self.view, *self.mirrors):
            v.update()

    def assignment_choices(self):
        menu = self.assign_menu
        menu.clear()
        cs = self.connected_players
        source = self.pick.currentData()
        for n in range(1, 5):
            pad = next((c for c in cs if c["player"] == n), None)
            label = f"Swap with Player {n} ({pad.get('name') or 'Controller'})" if pad else f"Move to Player {n}"
            action = menu.addAction(f"Player {n} (current)" if n == source else label)
            action.setEnabled(n != source)
            action.triggered.connect(lambda _, target=n: status.ask_assignment(cs, source, target))

    def picked_other(self) -> None:
        self.cfg_cache = None
        self.clear_readings()
        self.connect()

    def connect(self) -> None:
        note = status.read()
        light = note.get("light")
        self.view.light = QColor(light) if light else None
        cs = self.controllers(note)
        self.refresh_pick(cs)
        c = self.chosen(cs)
        key = (c.get("ids"), c.get("player"), c.get("binding")) if c else None
        if key != getattr(self, "_source", None):
            self._source = key
            self.clear_readings()
            self.cfg_cache = None
        self.dress(c)
        summary = ["Click a button to edit the selected Settings profile."]
        if c:
            cfg = self.settings_in_use()
            path = self.cfg_cache[1]
            profile = "All games" if path == tuning.CONFIG_PATH else profiles.profiles().get(path.stem, path.stem)
            summary[:0] = [f"Player {c['player']}", profile, f"Voice {cfg.voice}"]
        self.summary.setText("   ·   ".join(summary))
        if self.last_state is not None and self.preview.isChecked():
            self.show_state(self.last_state)
        if self.fd is not None:
            return
        node = device.gamepad_hidraw()
        if node is None:
            if self.live_listen():
                return
            self.note.setText("Controller off or asleep: switch it on and this lights up.")
            return
        self.live_stop()
        try:
            self.fd = os.open(node, os.O_RDONLY | os.O_NONBLOCK)
            self.decoder = device.decoder_for(node)
        except OSError:
            self.note.setText("Can't read the controller: run the installer so this account "
                              "is allowed to (see README).")
            return
        self.notifier = QSocketNotifier(self.fd, QSocketNotifier.Type.Read, self)
        self.notifier.activated.connect(lambda *_: self.read())
        self.note.setText("Press a button to see it light up. Rest the sticks to check for drift.")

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
        self.show_state(st)

    # -- when the driver holds the controller, it passes the presses on ----------------------
    def live_listen(self, player: int | None = None) -> bool:
        """Show the presses the driver passes on (that player's only, if given). True while
        a driven controller is there to show."""
        note = status.read()
        if not any(isinstance(c, dict) and c.get("connection") for c in note.get("controllers") or []):
            self.live_stop()
            return False
        if self.live is None:
            self.live = livefeed.Listener("test", self.show_state, self)
        self.live.player = player
        if not self.live.on:
            if not self.live.start():
                return False
            self.note.setText("Press a button to see it light up. Rest the sticks to check for drift.")
        if self.isVisible():
            self.live.poke()
        return True

    def live_stop(self) -> None:
        if self.live is not None:
            self.live.stop()

    def clear_readings(self):
        self.last_state = None
        self.view.pressed = set()
        self.view.triggers = {}
        self.view.sticks = {}
        self.view.out_sticks = self.view.out_triggers = None
        self.update_readings()

    def refresh_preview(self, enabled):
        for widget in self.tuned:
            widget.setVisible(enabled)
        if self.last_state is not None:
            self.show_state(self.last_state)
        self.update_readings()

    def update_readings(self):
        v = self.view
        for (row, key), label in self.values.items():
            axes = v.sticks if row == 1 else v.out_sticks
            pulls = v.triggers if row == 1 else v.out_triggers
            if axes and key in axes:
                amount = min(1.0, math.hypot(*axes[key]))
            else:
                amount = (pulls or {}).get(key)
            text = "—" if amount is None or self.last_state is None else f"{amount:.1%}"
            if text != label.text():
                label.setText(text)

    def show_state(self, st) -> None:
        self.last_state = st
        v = self.view
        v.pressed = set(st.pressed)
        v.triggers = {"LT": st.lt / 1023, "RT": st.rt / 1023}
        v.sticks = {"LS": (st.lx / 32768, st.ly / 32768), "RS": (st.rx / 32768, st.ry / 32768)}
        if self.preview.isChecked():
            cfg = self.settings_in_use()
            lx, ly, rx, ry = tuning.sticks(st.lx, st.ly, st.rx, st.ry, st.pressed, cfg)
            v.out_sticks = {"LS": (lx / 32768, ly / 32768), "RS": (rx / 32768, ry / 32768)}
            v.out_triggers = {"LT": tuning.trigger(st.lt, cfg), "RT": tuning.trigger(st.rt, cfg)}
        else:
            v.out_sticks = v.out_triggers = None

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
        self.clear_readings()


class GameDialog(QDialog):
    """Pick a game to make a profile for: a running program or an installed Steam game."""

    def __init__(self, taken: set[str], parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("New game profile")
        self.choice: tuple[str, str] | None = None
        running = profiles.running_appid()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search your games")
        self.list = QListWidget()
        games = profiles.steam_games()
        if running and running not in games and running.isdigit():  # a non-Steam game in Steam
            games = {running: f"The game running now (Steam id {running})", **games}

        def heading(text: str) -> None:
            item = QListWidgetItem(text)
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            f = item.font()
            f.setBold(True)
            item.setFont(f)
            self.list.addItem(item)

        programs = {k: v for k, v in profiles.running_programs().items() if k not in taken}
        if programs:
            heading("Running now (any game: Heroic, Lutris, emulators...)")
            for pid, name in programs.items():
                item = QListWidgetItem(f"{name}   ▶ running")
                item.setData(Qt.ItemDataRole.UserRole, (pid, name))
                self.list.addItem(item)
        heading("Steam games")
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
        intro = QLabel("Which game? The new profile starts as a copy of the settings on "
                       "screen. Not a Steam game? Start it first, then pick it under "
                       "<i>Running now</i>.")
        intro.setWordWrap(True)
        col.addWidget(intro)
        col.addWidget(self.search)
        col.addWidget(self.list, 1)
        col.addLayout(row)
        self.resize(460, 520)

    def filter(self, text: str) -> None:
        for i in range(self.list.count()):
            item = self.list.item(i)
            item.setHidden(bool(text) and (item.data(Qt.ItemDataRole.UserRole) is None
                                           or text.lower() not in item.text().lower()))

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


def number_field(slider: QSlider, *, offset=0, decimals=0, suffix="") -> QDoubleSpinBox:
    """Bind an editor in displayed units, committing typed changes only on Enter or blur."""
    edit = QDoubleSpinBox()
    edit.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
    edit.setKeyboardTracking(False)
    edit.setDecimals(decimals)
    scale = 10 ** decimals
    edit.setRange(offset + slider.minimum() / scale, offset + slider.maximum() / scale)
    edit.setSingleStep(1 / scale)
    edit.setSuffix(suffix)
    edit.setAlignment(Qt.AlignmentFlag.AlignRight)
    edit.setToolTip(f"Type a value from {edit.minimum():g} to {edit.maximum():g} or use the arrow keys.")

    def sync(pos):
        blocked = edit.blockSignals(True)
        edit.setValue(offset + pos / scale)
        edit.blockSignals(blocked)

    sync(slider.value())
    slider.valueChanged.connect(sync)
    edit.valueChanged.connect(lambda value: slider.setValue(round((value - offset) * scale)))
    return edit


class Slider(QWidget):
    """Slider and numeric entry, with one tick per displayed unit."""

    def __init__(self, lo: float, hi: float, fmt, *, suffix="%", decimals=0) -> None:
        super().__init__()
        self.lo, self.hi, self.fmt = lo, hi, fmt
        self.s = QSlider(Qt.Orientation.Horizontal)
        units = 100 if suffix == "%" else 1
        self.ticks = units * 10 ** decimals
        self.s.setRange(0, round((hi - lo) * self.ticks))
        self.label = number_field(self.s, offset=lo * units, decimals=decimals, suffix=suffix)
        self.label.setMinimumWidth(70)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.s, 1)
        row.addWidget(self.label)
        self.s.valueChanged.connect(self.describe)

    def describe(self):
        self.s.setToolTip(self.fmt(self.value()))

    def value(self) -> float:
        exact = getattr(self, "exact", None)
        if exact is not None and exact[0] == self.s.value():
            return exact[1]
        return round(self.lo + self.s.value() / self.ticks, 4)

    def set(self, v: float) -> None:
        v = min(self.hi, max(self.lo, v))
        pos = round((v - self.lo) * self.ticks)
        self.exact = (pos, v)
        self.s.setValue(pos)
        self.describe()


def pct(v: float) -> str:
    return f"{v * 100:.0f}%"


def feel(v: float) -> str:
    if v == 1:
        return "normal"
    return f"finer ({v:.2f})" if v > 1 else f"quicker ({v:.2f})"


def tip_text(text: str) -> str:
    """Rich text, so a long explanation wraps instead of running across the screen."""
    return "<p>" + text.replace("\n", "<br>") + "</p>"


class ClickForTip(QObject):
    """Clicking something with an explanation shows it straight away (for touch screens
    and the Steam Deck, where there's no hovering)."""

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Type.MouseButtonPress and isinstance(obj, QWidget) \
                and obj.toolTip():
            QToolTip.showText(QCursor.pos(), obj.toolTip(), obj)
        return False


CLICK_FOR_TIP = ClickForTip()
HELP = "&nbsp;<span style='color:{c}'>(?)</span>"


def explain(name: str, hint: str) -> QLabel:
    """A setting's name in bold with a (?): hovering or clicking shows what it does."""
    label = QLabel()
    label.setProperty("hint", hint)
    label.setToolTip(tip_text(hint))
    label.installEventFilter(CLICK_FOR_TIP)
    set_explained(label, name)
    return label


def set_explained(label: QLabel, name: str) -> None:
    label.setText(f"<b>{name}</b>" + HELP.format(c=T.accent))


def fold_descriptions(root: QWidget, longer_than: int = 110) -> None:
    """Shorten long explanations to their first sentence and a (?) that shows the rest.
    Labels marked live (their text changes as things happen) are left alone."""
    for label in root.findChildren(QLabel):
        text = label.text()
        if len(text) <= longer_than or "<" in text or label.property("live") \
                or not label.wordWrap():
            continue
        m = re.match(r"(.+?[.:!?])\s", text)
        if not m or len(m.group(1)) > longer_than + 40:
            continue
        label.setToolTip(tip_text(text))
        label.setProperty("full_text", text)
        label.setText(m.group(1).rstrip(":").rstrip() + ("…" if m.group(1).endswith(":") else "")
                      + HELP.format(c=T.accent))
        label.installEventFilter(CLICK_FOR_TIP)


HINTS = {
    "deadzone": "Ignores tiny movements near the middle. Raise it if you move or look around "
                "without touching the stick.",
    "outer": "How far you push before it counts as all the way. Lower it if you have to shove "
             "the stick right to the edge.",
    "curve": "Normal reacts evenly. Finer makes small pushes slower, for careful aiming. "
             "Quicker makes small pushes react more.",
    "x_speed": "How fast left and right goes (on the aiming stick, how fast you turn). Under "
               "100% is slower; over 100% reaches top speed with a smaller push.",
    "anti": "Pushes past the game's own dead zone, so the slightest movement registers. "
            "Start around 10-20%; too much makes small movements jumpy.",
    "y_speed": "How fast up and down goes. On the aiming stick, lower it if your aim keeps "
               "ending up in the sky or the floor.",
}

AIM_PRESETS = [
    ("Default", {"key": "default", "tip": "Restore the original response."}),
    ("Precise aiming", {"key": "precise", "tip": "Finer small movements, slower up and down."}),
    ("Fast turning", {"key": "fast", "tip": "Quick response and faster turns."}),
    ("Competitive", {"key": "competitive", "tip": "Tiny dead zone and strong anti-dead zone."}),
    ("Worn stick", {"key": "worn", "tip": "Larger dead zone and a lower full-push point."}),
]

KBM_KEYS = presets.KBM_KEYS

SLEEP_CHOICES = [("As the controller has it", -1), ("1 minute", 1), ("5 minutes", 5),
                 ("10 minutes", 10), ("15 minutes", 15), ("30 minutes", 30), ("1 hour", 60),
                 ("Never", 0)]


def backup_box() -> QGroupBox:
    box = QGroupBox("Back up and restore")
    col = QVBoxLayout(box)
    text = QLabel("Saves all your settings, game profiles, macros, controller choices, sounds and learned layouts in one "
                  "file, to keep safe or move to another computer. Restoring keeps a copy of "
                  "the settings it replaces, next to them, in case you change your mind.")
    text.setWordWrap(True)
    col.addWidget(text)
    row = QHBoxLayout()
    save_b = QPushButton("Back up everything…")
    load_b = QPushButton("Restore from a backup…")
    row.addWidget(save_b)
    row.addWidget(load_b)
    row.addStretch(1)
    col.addLayout(row)
    note = theme.muted(QLabel())
    note.setWordWrap(True)
    note.setProperty("live", True)
    col.addWidget(note)

    def do_save() -> None:
        from buff import backup
        name = os.path.join(os.path.expanduser("~"), f"buff-settings-{time.strftime('%Y-%m-%d')}.zip")
        path, _ = QFileDialog.getSaveFileName(box, "Back up Buff's settings", name,
                                              "Buff backup (*.zip)")
        if not path:
            return
        try:
            n = backup.save(Path(path))
            note.setText(f"Saved {n} file{'s' if n != 1 else ''} to {path}")
        except OSError as e:
            note.setText(f"Couldn't save it: {e}")

    def do_load() -> None:
        from buff import backup
        path, _ = QFileDialog.getOpenFileName(box, "Restore Buff's settings",
                                              os.path.expanduser("~"), "Buff backup (*.zip)")
        if not path:
            return
        try:
            names = backup.check(Path(path))
        except (ValueError, OSError) as e:
            note.setText(f"Couldn't use it: {e}")
            return
        if not names:
            note.setText("This backup has no settings to restore.")
            return
        extra = tuple(sorted(set(backup.files()) - set(names)))
        confirm = QMessageBox(box)
        confirm.setWindowTitle("Restore settings")
        confirm.setText(f"Restore {len(names)} files? Matching files will be replaced. "
                        "Buff keeps a copy of the current settings first.")
        confirm.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        confirm.setDefaultButton(QMessageBox.StandardButton.No)
        exact = QCheckBox(f"Also remove {len(extra)} local files absent from the backup")
        if extra:
            confirm.setCheckBox(exact)
            confirm.setDetailedText("Only on this computer:\n" + "\n".join(extra))
        if confirm.exec() != QMessageBox.StandardButton.Yes:
            return
        try:
            n, before = backup.restore(Path(path), remove=extra if exact.isChecked() else ())
        except (ValueError, OSError) as e:
            note.setText(f"Couldn't restore it: {e}")
            return
        note.setText(f"Restored {n} files. The driver uses them within a second; reopen Buff "
                     "to see them here." + (f" Your old settings are in {before}" if before else ""))
    save_b.clicked.connect(do_save)
    load_b.clicked.connect(do_load)
    return box


def seen_ago(at: float, now: float | None = None) -> str:
    """'just now', '25 minutes ago', 'today at 19:53', 'yesterday at 08:10', 'on 3 Dec'."""
    import time as _time
    now = _time.time() if now is None else now
    gone = max(0.0, now - at)
    if gone < 90:
        return "just now"
    if gone < 3600:
        return f"{round(gone / 60)} minutes ago"
    when, today = _time.localtime(at), _time.localtime(now)
    clock = _time.strftime("%H:%M", when)
    days = (_time.mktime(today[:3] + (0, 0, 0, 0, 0, -1)) - _time.mktime(when[:3] + (0, 0, 0, 0, 0, -1))) / 86400
    if round(days) == 0:
        return f"today at {clock}"
    if round(days) == 1:
        return f"yesterday at {clock}"
    return _time.strftime("on %-d %b", when)


def last_seen_lines(seen: dict, on_ids: set[str], now: float | None = None) -> list[str]:
    """For the Find box: each controller that's off, when it was last on, and whether its
    battery was going (most recent first)."""
    lines = []
    for ids, e in sorted(seen.items(), key=lambda kv: -float(kv[1].get("at") or 0)):
        if ids in on_ids or not e.get("at"):
            continue
        line = f"{e.get('name') or ids}: last on {seen_ago(float(e['at']), now)}"
        b = e.get("battery")
        if isinstance(b, (int, float)):
            line += f", battery {b:.0f}%"
            if b <= status.NEARLY_EMPTY:
                line += ". It was nearly flat, so it may not switch on until it's charged"
        lines.append(line + ".")
    return lines


class FindBox(QGroupBox):
    """Find my controller. One that's on is buzzed and flashed; one that's off can't be
    reached at all (its radio is off too), so the box says when it was last on and can
    buzz it the moment someone switches it on."""

    WAIT_FOR = 3600

    def __init__(self) -> None:
        super().__init__("Find my controller")
        col = QVBoxLayout(self)
        top = QHBoxLayout()
        self.text = QLabel()
        self.button = QPushButton("Buzz and flash")
        self.button.clicked.connect(lambda: status.ask_find())
        top.addWidget(self.text)  # the button right after what it does, not across the page
        top.addWidget(self.button)
        top.addStretch(1)
        col.addLayout(top)
        self.seen = QLabel()
        self.seen.setWordWrap(True)
        col.addWidget(self.seen)
        wait_row = QHBoxLayout()
        self.wait_text = QLabel()
        self.wait_button = QPushButton()
        self.wait_button.clicked.connect(self.toggle_wait)
        self.waiting = False
        wait_row.addWidget(self.wait_text)
        wait_row.addWidget(self.wait_button)
        wait_row.addStretch(1)
        col.addLayout(wait_row)
        self.show_note({})

    def off_ones(self) -> list[tuple[str, str]]:
        """(ids, name) of the remembered controllers that are off, most recent first."""
        note = self.note
        on = {c.get("ids") for c in note.get("controllers") or [] if isinstance(c, dict)} \
            if note.get("connected") else set()
        seen = status.last_seen()
        return [(ids, e.get("name") or ids)
                for ids, e in sorted(seen.items(), key=lambda kv: -float(kv[1].get("at") or 0))
                if ids not in on]

    def toggle_wait(self) -> None:
        if self.waiting:  # (what the button said, not what the file says by now: if it
            status.stop_waiting()  # was found a moment ago, Stop mustn't start a new wait)
            self.show_note(self.note)
            return
        off = self.off_ones()
        if len(off) <= 1:  # the one that's off (or, knowing none yet, whichever comes on)
            self.wait_for([ids for ids, _ in off])
            return
        menu = QMenu(self)  # which one is lost?
        for ids, name in off:
            menu.addAction(name).triggered.connect(lambda _=False, i=ids: self.wait_for([i]))
        menu.addSeparator()
        menu.addAction("Any of them").triggered.connect(
            lambda: self.wait_for([ids for ids, _ in off]))
        menu.exec(self.wait_button.mapToGlobal(self.wait_button.rect().bottomLeft()))

    def wait_for(self, ids: list[str]) -> None:
        status.wait_to_find(self.WAIT_FOR, ids)
        self.show_note(self.note)

    def show_note(self, note: dict) -> None:
        import time as _time
        self.note = note
        on = [c for c in note.get("controllers") or [] if isinstance(c, dict)] \
            if note.get("connected") else []
        reachable = [c for c in on if caps.can((c.get("can") or {}), "rumble")
                     or caps.can((c.get("can") or {}), "lights")]
        if reachable:
            self.text.setText("Lost in the couch? The controllers that are on buzz hard and "
                              "flash for 10 seconds.")
        elif on:
            self.text.setText("The controller that's on can't buzz or light up, so Buff can't "
                              "help find it.")
        else:
            self.text.setText("No controller is on. One that's switched off can't be reached: "
                              "its radio is off too.")
        self.button.setEnabled(bool(reachable))
        lines = last_seen_lines(status.last_seen(), {c.get("ids") for c in on})
        self.seen.setText("\n".join(lines))
        self.seen.setVisible(bool(lines))
        until, wanted = status.waiting_until(), status.waiting_for()
        self.waiting = bool(until and wanted is not None)
        got = status.found()
        if self.waiting:
            names = {ids: name for ids, name in self.off_ones()}
            who = (" or ".join(names.get(i, i) for i in wanted) if wanted
                   else "the next controller switched on")
            self.wait_text.setText(
                f"Waiting for {who}: it buzzes and flashes the moment it's switched on (until "
                f"{_time.strftime('%H:%M', _time.localtime(until))}). Others are left alone.")
            self.wait_button.setText("Stop waiting")
        elif got:
            self.wait_text.setText(
                f"Found: {got[0]} came on at {_time.strftime('%H:%M', _time.localtime(got[1]))} "
                "and buzzed. Press any button on it to stop the buzzing.")
            self.wait_button.setText("Look for another")
        else:
            self.wait_text.setText("If it's off: wait for someone to switch it on (or sit on "
                                   "it), then buzz it at once.")
            self.wait_button.setText("Buzz it when it's switched on")


def overlay_choice(choice: str) -> str:
    if choice in ("none", tuning.AUTO_MENU):
        return "No button" if choice == "none" else EXTRA_NAMES[choice]
    key = tuning.overlay_key(choice)
    label = {"HOME": "SCUF button", "VIEW": "View", "MENU": "Menu"}.get(key, EXTRA_NAMES.get(key, key))
    return ("Tap " if key == choice else "Hold ") + label


def quick_menu_box() -> QGroupBox:
    """The Quick Menu Overlay's button: one choice for every game, saved straight away."""
    box = QGroupBox("Quick Menu Overlay")
    f = QFormLayout(box)
    combo = QComboBox()
    combo.setObjectName("button_pick")
    for b in tuning.MENU_BUTTONS:
        combo.addItem(overlay_choice(b), b)
    combo.setProperty("overlayChoice", "menu")
    current = tuning.load(tuning.CONFIG_PATH).menu_button
    combo.setCurrentIndex(max(0, combo.findData(current)))
    note = QLabel()

    def picked(_i: int) -> None:
        c = tuning.load(tuning.CONFIG_PATH)
        if tuning.same_shortcut(combo.currentData(), c.history_button):
            note.setText("That button already controls Button History.")
            combo.blockSignals(True)
            combo.setCurrentIndex(combo.findData(c.menu_button))
            combo.blockSignals(False)
            return
        c.menu_button = combo.currentData()
        try:
            tuning.save(c, tuning.CONFIG_PATH)
            note.setText("Saved. It works in every game." if c.menu_button != "none" else "Saved.")
        except OSError as e:
            note.setText(f"Couldn't save it: {e}")
    combo.currentIndexChanged.connect(picked)
    text = QLabel("Automatic opens the menu with one tap of G1. If a chosen button is "
                  "missing, Buff uses G1. Tap again to close. Use the d-pad to move, A to select "
                  "and B to go back. Choose Hold to keep short taps for the game. "
                  "Changes save immediately for every game.")
    text.setWordWrap(True)
    f.addRow(text)
    f.addRow(explain("Button", "Applies to all games, whatever profile is in use."), combo)

    def switch(attr: str, label: str, hint: str) -> None:
        check = QCheckBox(label)
        if attr == "menu_light":
            check.setProperty("needs", "lights")  # hidden for a controller without lights
        check.setToolTip(tip_text(hint))
        check.setChecked(getattr(tuning.load(tuning.CONFIG_PATH), attr))

        def changed(on: bool) -> None:
            c = tuning.load(tuning.CONFIG_PATH)
            setattr(c, attr, on)
            try:
                tuning.save(c, tuning.CONFIG_PATH)
                note.setText("Saved.")
            except OSError as e:
                note.setText(f"Couldn't save it: {e}")
        check.toggled.connect(changed)
        f.addRow(check)
    switch("menu_light", "Turn the controller's light amber while the menu is open",
           "So you can tell the game isn't getting your buttons.")
    switch("popups", "Show news over the game: low battery, settings switching, "
           "controller connected", "Short messages at the bottom of the screen, and a small "
           "battery mark in the corner at 15% or less until it's charging.")

    LOOK = {"menu_position": "position", "menu_x": "x", "menu_y": "y", "menu_size": "size",
            "menu_opacity": "opacity", "menu_accent": "accent"}

    def preview(**unsaved) -> None:
        """Show the real menu on screen with these looks, for a few seconds."""
        c = tuning.load(tuning.CONFIG_PATH)
        look_now = {short: getattr(c, attr) for attr, short in LOOK.items()} | unsaved
        from buff import quickmenu
        if not quickmenu.send({"menu": "preview", "look": look_now}):
            note.setText("To see a preview, Buff's tray program needs to be running "
                         "(Restart Buff starts it).")

    def setting(attr: str, value) -> None:
        c = tuning.load(tuning.CONFIG_PATH)
        setattr(c, attr, value)
        try:
            tuning.save(c, tuning.CONFIG_PATH)
            note.setText("Saved.")
        except OSError as e:
            note.setText(f"Couldn't save it: {e}")
            return
        if attr in LOOK:
            preview()
    look = tuning.load(tuning.CONFIG_PATH)

    def choice(attr: str, label: str, hint: str, items: list[tuple[str, object]]) -> QComboBox:
        combo = QComboBox()
        for text, value in items:
            combo.addItem(text, value)
        at = combo.findData(getattr(look, attr))
        if at < 0:
            combo.addItem("Your own", getattr(look, attr))
            at = combo.count() - 1
        combo.setCurrentIndex(at)
        combo.currentIndexChanged.connect(lambda _i: setting(attr, combo.currentData()))
        f.addRow(explain(label, hint), combo)
        return combo
    where = choice("menu_position", "Where it shows", "Where on the screen the menu sits, "
                   "on the monitor with your game. \"Your own spot\" is where you dragged it.",
                   [("Top left", "top_left"), ("Top middle", "top"), ("Top right", "top_right"),
                    ("Middle left", "left"), ("Centre", "center"), ("Middle right", "right"),
                    ("Bottom left", "bottom_left"), ("Bottom middle", "bottom"),
                    ("Bottom right", "bottom_right"), ("Your own spot", "custom")])

    def drag_to_place() -> None:
        d = PlaceMenu(box.window())
        if d.exec() == QDialog.DialogCode.Accepted:
            c = tuning.load(tuning.CONFIG_PATH)
            c.menu_position, c.menu_x, c.menu_y = "custom", d.x_frac, d.y_frac
            try:
                tuning.save(c, tuning.CONFIG_PATH)
                note.setText("Saved. It shows there next time you open the menu.")
            except OSError as e:
                note.setText(f"Couldn't save it: {e}")
                return
            where.blockSignals(True)
            where.setCurrentIndex(where.findData("custom"))
            where.blockSignals(False)
            preview()
    place = QPushButton("Drag to place…")
    place.setToolTip("Opens a see-through screen with the menu on it: drag it exactly where "
                     "you want it.")
    place.clicked.connect(drag_to_place)
    f.addRow("", place)
    choice("menu_size", "Size", "Bigger is easier to read from the couch.",
           [("Small", "small"), ("Normal", "normal"), ("Large", "large")])
    choice("menu_close", "Close by itself after", "How long the menu waits for a press "
           "before closing, so it's never left over the game.",
           [("15 seconds", 15), ("30 seconds", 30), ("1 minute", 60), ("2 minutes", 120),
            ("Never", 0)])

    solid = QSlider(Qt.Orientation.Horizontal)
    solid.setRange(50, 100)
    solid.setValue(round(look.menu_opacity * 100))
    solid.sliderReleased.connect(lambda: setting("menu_opacity", solid.value() / 100))
    solid.valueChanged.connect(lambda v: solid.isSliderDown() or setting("menu_opacity", v / 100))
    live = QTimer(solid)  # a preview while dragging, a few times a second
    live.setSingleShot(True)
    live.setInterval(120)
    live.timeout.connect(lambda: preview(opacity=solid.value() / 100))
    solid.valueChanged.connect(lambda _v: live.isActive() or live.start())
    ends = QHBoxLayout()
    ends.addWidget(theme.muted(QLabel("See-through")))
    ends.addWidget(solid, 1)
    ends.addWidget(number_field(solid, suffix="%"))
    ends.addWidget(theme.muted(QLabel("Solid")))
    f.addRow(explain("Background", "How much of the game shows through the menu."), ends)

    accents = [("Blue", "#4c9aff"), ("Purple", "#a970ff"), ("Pink", "#ff5fa2"),
               ("Red", "#ff5555"), ("Orange", "#ff9a3c"), ("Yellow", "#f5d442"),
               ("Green", "#4cd97b"), ("Teal", "#36cfc9"), ("White", "#f0f2f5")]
    accent = QComboBox()
    for name, hexa in accents:
        accent.addItem(colour_swatch(hexa), name, hexa)
    accent.addItem("Pick a colour…", "pick")
    at = accent.findData(look.menu_accent)
    if at < 0:
        accent.insertItem(0, colour_swatch(look.menu_accent), "Your own", look.menu_accent)
        at = 0
    accent.setCurrentIndex(at)

    def accent_picked(_i: int) -> None:
        value = accent.currentData()
        if value == "pick":
            dialog = QColorDialog(QColor(tuning.load(tuning.CONFIG_PATH).menu_accent), box)
            dialog.setWindowTitle("Quick Menu Overlay colour")
            dialog.currentColorChanged.connect(lambda col: preview(accent=col.name()))
            if not dialog.exec():
                preview()  # back to the saved colour
                return
            value = dialog.selectedColor().name()
            accent.blockSignals(True)
            accent.insertItem(0, colour_swatch(value), "Your own", value)
            accent.setCurrentIndex(0)
            accent.blockSignals(False)
        setting("menu_accent", value)
    accent.currentIndexChanged.connect(accent_picked)
    f.addRow(explain("Highlight colour", "The colour of the chosen row, switches and bars, "
                     "and of the pop-ups."), accent)

    show = QPushButton("Show the menu now")
    show.setToolTip("Shows the menu on screen for a few seconds, as it will look in a game. "
                    "It also shows by itself while you change how it looks.")
    show.clicked.connect(lambda: preview())
    f.addRow("", show)
    arrange = QPushButton("Arrange the menu…")
    arrange.setToolTip("Put the rows of each page in your own order, and hide the ones you "
                       "don't use.")
    def edit_layout() -> None:
        if MenuLayoutDialog(box).exec():
            preview()

    arrange.clicked.connect(edit_layout)
    f.addRow(arrange)
    f.addRow(note)
    return box


class PlaceMenu(QDialog):
    """A see-through full-screen window with a stand-in for the menu, to drag where you
    want it. Enter or Save keeps it; Esc cancels."""

    def __init__(self, parent=None, kind: str = "menu") -> None:
        super().__init__(parent)
        from buff import overlay, quickmenu
        self.kind = kind
        self.setWindowTitle("Place the overlay")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        c = tuning.load(tuning.CONFIG_PATH)
        if kind == "history":
            scale = tuning.MENU_SIZES.get(c.history_size, 1.0)
            self.box_w = round(overlay.History.WIDE * scale)
            self.box_h = round((76 + overlay.History.ROW * c.history_rows) * scale)
            self.label = "Button History Overlay"
            spot = (c.history_position, c.history_x, c.history_y)
        else:
            scale = tuning.MENU_SIZES.get(c.menu_size, 1.0)
            rows = len(quickmenu.page_rows("main", c.menu_order, c.menu_hidden))
            self.box_w = round(overlay.WIDTH * scale)
            self.box_h = round((72 + overlay.ROW * rows + 70) * scale)
            self.label = "Quick Menu Overlay"
            spot = (c.menu_position, c.menu_x, c.menu_y)
        self.accent = QColor(c.menu_accent)
        screen = (parent.screen() if parent else None) or QApplication.primaryScreen()
        self.setGeometry(screen.geometry())
        self.room = screen.availableGeometry().translated(-screen.geometry().topLeft())
        self.box_h = min(self.box_h, self.room.height())
        _, _, (px, py) = overlay.menu_spot(*spot, (self.room.width(), self.room.height()),
                                           (self.box_w, self.box_h))
        self.pos_x, self.pos_y = px, py
        self.grab_at = None
        self.x_frac, self.y_frac = c.menu_x, c.menu_y
        lay = QVBoxLayout(self)
        lay.addStretch(1)
        row = QHBoxLayout()
        row.addStretch(1)
        for text, slot in (("Save", self.accept), ("Cancel", self.reject)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addSpacing(40)

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.showFullScreen()

    def box(self):
        from PySide6.QtCore import QRect
        return QRect(self.room.left() + self.pos_x, self.room.top() + self.pos_y,
                     self.box_w, self.box_h)

    def mousePressEvent(self, e) -> None:
        if self.box().contains(e.position().toPoint()):
            self.grab_at = e.position().toPoint() - self.box().topLeft()

    def mouseMoveEvent(self, e) -> None:
        if self.grab_at is None:
            return
        at = e.position().toPoint() - self.grab_at - self.room.topLeft()
        self.pos_x = max(0, min(self.room.width() - self.box_w, at.x()))
        self.pos_y = max(0, min(self.room.height() - self.box_h, at.y()))
        self.update()

    def mouseReleaseEvent(self, _e) -> None:
        self.grab_at = None

    def mouseDoubleClickEvent(self, e) -> None:
        if self.box().contains(e.position().toPoint()):
            self.accept()

    def keyPressEvent(self, e) -> None:
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.accept()
            return
        step = 10 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
        moves = {Qt.Key.Key_Left: (-step, 0), Qt.Key.Key_Right: (step, 0),
                 Qt.Key.Key_Up: (0, -step), Qt.Key.Key_Down: (0, step)}
        if e.key() in moves:  # arrow keys nudge it one pixel (ten with Shift)
            dx, dy = moves[e.key()]
            self.pos_x = max(0, min(self.room.width() - self.box_w, self.pos_x + dx))
            self.pos_y = max(0, min(self.room.height() - self.box_h, self.pos_y + dy))
            self.update()
            return
        super().keyPressEvent(e)

    def accept(self) -> None:
        free_w, free_h = self.room.width() - self.box_w, self.room.height() - self.box_h
        self.x_frac = self.pos_x / free_w if free_w > 0 else 0.0
        self.y_frac = self.pos_y / free_h if free_h > 0 else 0.0
        super().accept()

    def paintEvent(self, _e) -> None:
        from PySide6.QtGui import QPainter, QPen
        from PySide6.QtCore import QRectF
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(0, 0, 0, 110))
        p.setPen(QColor(240, 242, 245))
        f = p.font()
        f.setPointSizeF(13)
        p.setFont(f)
        p.drawText(QRectF(self.rect()).adjusted(0, 40, 0, 0),
                   Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                   "Drag it where you want it.\nArrow keys nudge it (Shift: faster). "
                   "Enter or Save keeps it, Esc cancels.")
        r = QRectF(self.box())
        p.setBrush(QColor(22, 24, 31, 235))
        p.setPen(QPen(self.accent, 2))
        p.drawRoundedRect(r, 18, 18)
        p.setPen(QColor(240, 242, 245))
        f.setBold(True)
        p.setFont(f)
        p.drawText(r.adjusted(24, 20, -24, 0), Qt.AlignmentFlag.AlignTop, "Buff")
        f.setBold(False)
        f.setPointSizeF(10.5)
        p.setFont(f)
        p.setPen(QColor(150, 158, 175))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.label + "\n(drag me)")
        p.end()


def history_box() -> QGroupBox:
    """The button history overlay: its button and how it looks. Saved straight away."""
    box = QGroupBox("Button History Overlay")
    f = QFormLayout(box)
    note = QLabel()
    text = QLabel("Changes here save straight away and apply to every game. It shows the "
                  "buttons you press over the game, newest at the bottom, with the time "
                  "between presses. Automatic leaves it without a button: pick one (a paddle or "
                  "a G key works well). Tap again to hide. "
                  "Choose Hold to keep short taps for the game.")
    text.setWordWrap(True)
    f.addRow(text)
    history = QComboBox()
    history.setObjectName("button_pick")
    history.setProperty("overlayChoice", "history")
    for b in tuning.MENU_BUTTONS:
        history.addItem(overlay_choice(b), b)
    history.setCurrentIndex(max(0, history.findData(tuning.load(tuning.CONFIG_PATH).history_button)))

    def history_picked(_i: int) -> None:
        c = tuning.load(tuning.CONFIG_PATH)
        if tuning.same_shortcut(c.menu_button, history.currentData()):
            note.setText("That button already opens the Quick Menu Overlay.")
            history.blockSignals(True)
            history.setCurrentIndex(history.findData(c.history_button))
            history.blockSignals(False)
            return
        c.history_button = history.currentData()
        try:
            tuning.save(c, tuning.CONFIG_PATH)
            note.setText("Saved.")
        except OSError as e:
            note.setText(f"Couldn't save it: {e}")
    history.currentIndexChanged.connect(history_picked)
    f.addRow(explain("Button", "Press this button to show, over the game, the buttons "
                     "you press: newest at the bottom, older ones rising and fading, with the "
                     "time between presses and what's held now. Good for practising combos. "
                     "Press it again to hide. (G5 also switches the controller's eco mode; "
                     "Buff switches that back off if you keep rumble on.)"), history)


    LOOK = {"history_rows": "rows", "history_seconds": "seconds",
            "history_position": "position", "history_x": "x", "history_y": "y",
            "history_size": "size", "history_opacity": "opacity", "history_timing": "timing"}

    def preview(**unsaved) -> None:
        c = tuning.load(tuning.CONFIG_PATH)
        look_now = {short: getattr(c, attr) for attr, short in LOOK.items()} | unsaved
        from buff import quickmenu
        if not quickmenu.send({"history": "preview", "look": look_now}):
            note.setText("To see a preview, Buff's tray program needs to be running "
                         "(Restart Buff starts it).")

    def setting(attr: str, value) -> None:
        c = tuning.load(tuning.CONFIG_PATH)
        setattr(c, attr, value)
        try:
            tuning.save(c, tuning.CONFIG_PATH)
            note.setText("Saved.")
        except OSError as e:
            note.setText(f"Couldn't save it: {e}")
            return
        if attr in LOOK:
            preview()
    look = tuning.load(tuning.CONFIG_PATH)

    def choice(attr: str, label: str, hint: str, items: list) -> QComboBox:
        combo = QComboBox()
        for name, value in items:
            combo.addItem(name, value)
        at = combo.findData(getattr(look, attr))
        if at < 0:
            combo.addItem(f"Your own ({getattr(look, attr):g})" if isinstance(
                getattr(look, attr), (int, float)) else "Your own", getattr(look, attr))
            at = combo.count() - 1
        combo.setCurrentIndex(at)
        combo.currentIndexChanged.connect(lambda _i: setting(attr, combo.currentData()))
        f.addRow(explain(label, hint), combo)
        return combo
    choice("history_rows", "How many rows", "How many presses it keeps on screen at once; "
           "older ones drop off the top.",
           [(str(n), n) for n in (4, 6, 8, 12, 16, 20, 25, 30)])
    choice("history_seconds", "Each row stays", "How long a press stays before it fades "
           "away. Longer is handy for checking a long combo afterwards.",
           [("2 seconds", 2.0), ("4 seconds", 4.0), ("6 seconds", 6.0), ("10 seconds", 10.0),
            ("20 seconds", 20.0), ("30 seconds", 30.0), ("1 minute", 60.0)])
    where = choice("history_position", "Where it shows", "Where on the screen it sits, on "
                   "the monitor with your game.",
                   [("Top left", "top_left"), ("Top middle", "top"), ("Top right", "top_right"),
                    ("Middle left", "left"), ("Centre", "center"), ("Middle right", "right"),
                    ("Bottom left", "bottom_left"), ("Bottom middle", "bottom"),
                    ("Bottom right", "bottom_right"), ("Your own spot", "custom")])

    def drag_to_place() -> None:
        d = PlaceMenu(box.window(), kind="history")
        if d.exec() == QDialog.DialogCode.Accepted:
            c = tuning.load(tuning.CONFIG_PATH)
            c.history_position, c.history_x, c.history_y = "custom", d.x_frac, d.y_frac
            try:
                tuning.save(c, tuning.CONFIG_PATH)
                note.setText("Saved.")
            except OSError as e:
                note.setText(f"Couldn't save it: {e}")
                return
            where.blockSignals(True)
            where.setCurrentIndex(where.findData("custom"))
            where.blockSignals(False)
            preview()
    place = QPushButton("Drag to place…")
    place.clicked.connect(drag_to_place)
    f.addRow("", place)
    choice("history_size", "Size", "Bigger is easier to read from the couch.",
           [("Small", "small"), ("Normal", "normal"), ("Large", "large")])
    solid = QSlider(Qt.Orientation.Horizontal)
    solid.setRange(30, 100)
    solid.setValue(round(look.history_opacity * 100))
    solid.sliderReleased.connect(lambda: setting("history_opacity", solid.value() / 100))
    solid.valueChanged.connect(lambda v: solid.isSliderDown() or setting("history_opacity", v / 100))
    live = QTimer(solid)
    live.setSingleShot(True)
    live.setInterval(120)
    live.timeout.connect(lambda: preview(opacity=solid.value() / 100))
    solid.valueChanged.connect(lambda _v: live.isActive() or live.start())
    ends = QHBoxLayout()
    ends.addWidget(theme.muted(QLabel("See-through")))
    ends.addWidget(solid, 1)
    ends.addWidget(number_field(solid, suffix="%"))
    ends.addWidget(theme.muted(QLabel("Solid")))
    f.addRow(explain("Background", "How much of the game shows through it."), ends)
    for attr, label, hint in (
            ("history_timing", "Show the time between presses",
             "The milliseconds since the press before, beside each row (under 3 seconds)."),
            ("history_right_stick", "Show the right stick's direction too",
             "Like the left stick: 8 directions, once pushed past 60%. Off by default, "
             "since aiming would fill the list.")):
        check = QCheckBox(label)
        check.setToolTip(tip_text(hint))
        check.setChecked(getattr(look, attr))
        check.toggled.connect(lambda on, a=attr: setting(a, on))
        f.addRow(check)
    show = QPushButton("Show it now")
    show.setToolTip("Shows it on screen for a few seconds with some sample presses. It also "
                    "shows by itself while you change how it looks.")
    show.clicked.connect(lambda: preview())
    f.addRow("", show)
    f.addRow(note)
    return box


def colour_swatch(hexa: str) -> QIcon:
    from PySide6.QtGui import QPixmap
    pix = QPixmap(14, 14)
    pix.fill(QColor(hexa))
    return QIcon(pix)


class MenuLayoutDialog(QDialog):
    """Each Quick Menu Overlay page's rows: drag them (or use Up and Down) into order, and untick
    the ones to hide."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        from buff import quickmenu
        self.qm = quickmenu
        self.setWindowTitle("Arrange the Quick Menu Overlay")
        self.resize(420, 520)
        c = tuning.load(tuning.CONFIG_PATH)
        self.order = {page: list(v) for page, v in c.menu_order.items()}
        self.hidden = set(c.menu_hidden)
        lay = QVBoxLayout(self)
        self.page = QComboBox()
        titles = quickmenu.PAGE_TITLES | {"main": "First page"}
        for page in tuning.MENU_PAGES:
            self.page.addItem(titles[page], page)
        lay.addWidget(self.page)
        hint = QLabel("Drag rows, or select one and use Up and Down. Untick a row to hide it.")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.list = QListWidget()
        self.list.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        up, down, reset = QPushButton("Up"), QPushButton("Down"), QPushButton("Buff's order")
        up.clicked.connect(lambda: self.move(-1))
        down.clicked.connect(lambda: self.move(1))
        reset.clicked.connect(self.reset)
        for b in (up, down, reset):
            row.addWidget(b)
        lay.addLayout(row)
        self.warn = QLabel()
        lay.addWidget(self.warn)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.shown_page = None
        self.page.currentIndexChanged.connect(lambda _i: self.show_page())
        self.show_page()

    def take(self) -> None:
        """Remember the page on show before leaving it."""
        if self.shown_page is None:
            return
        rows = [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())]
        self.order[self.shown_page] = rows
        for i in range(self.list.count()):
            item = self.list.item(i)
            r = item.data(Qt.ItemDataRole.UserRole)
            if item.checkState() == Qt.CheckState.Checked:
                self.hidden.discard(r)
            else:
                self.hidden.add(r)

    def show_page(self) -> None:
        self.take()
        page = self.page.currentData()
        self.shown_page = page
        self.list.clear()
        everything = self.qm.page_rows(page, self.order, [])
        for r in everything:
            if r == "back":
                continue
            item = QListWidgetItem(self.qm.row_label(r))
            item.setData(Qt.ItemDataRole.UserRole, r)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked if r in self.hidden
                               else Qt.CheckState.Checked)
            self.list.addItem(item)

    def move(self, d: int) -> None:
        i = self.list.currentRow()
        j = i + d
        if i < 0 or not 0 <= j < self.list.count():
            return
        item = self.list.takeItem(i)
        self.list.insertItem(j, item)
        self.list.setCurrentRow(j)

    def reset(self) -> None:
        page = self.page.currentData()
        self.order.pop(page, None)
        for r in self.qm.PAGES[page]:
            self.hidden.discard(r)
        self.shown_page = None
        self.show_page()

    def save(self) -> None:
        self.take()
        for page in tuning.MENU_PAGES:
            if not [r for r in self.qm.PAGES[page] if r != "back" and r not in self.hidden]:
                self.warn.setText("Each page needs at least one row showing.")
                return
        c = tuning.load(tuning.CONFIG_PATH)
        c.menu_order = {page: rows for page, rows in self.order.items()
                        if rows and rows != [r for r in self.qm.PAGES[page] if r != "back"]}
        c.menu_hidden = sorted(self.hidden)
        try:
            tuning.save(c, tuning.CONFIG_PATH)
        except OSError as e:
            self.warn.setText(f"Couldn't save it: {e}")
            return
        self.accept()


def headset_volume_box() -> QGroupBox:
    from buff import headset

    box = QGroupBox("Full headset volume")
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


class AudioCheck(QGroupBox):
    checked = Signal(object)
    applied = Signal(bool)

    def __init__(self):
        super().__init__("Audio check and balance")
        col = QVBoxLayout(self)
        self.note = QLabel("Start your game and call, then check audio.")
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setWordWrap(True)
        col.addWidget(self.note)
        self.refresh = QPushButton("Check audio / refresh streams")
        self.refresh.clicked.connect(self.check)
        col.addWidget(self.refresh)
        self.inputs = QComboBox()
        self.inputs.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        col.addWidget(QLabel("Active mic streams · open a voice test in Steam or Discord, then refresh"))
        col.addWidget(self.inputs)
        self.route = QPushButton("Use Buff clean mic for this stream")
        self.route.setEnabled(False)
        self.route.clicked.connect(self.route_input)
        col.addWidget(self.route)
        self.game, self.chat = QComboBox(), QComboBox()
        for title, combo in (("Game", self.game), ("Chat", self.chat)):
            col.addWidget(QLabel(title))
            col.addWidget(combo)
        col.addWidget(QLabel("More game ←     0 restores levels from the last check     → More chat"))
        self.mix = Slider(-1, 1, pct)
        self.mix.set(0)
        col.addWidget(self.mix)
        self.apply = QPushButton("Apply balance")
        self.apply.clicked.connect(self.change)
        self.apply.setEnabled(False)
        col.addWidget(self.apply)
        self.result = QLabel()
        col.addWidget(self.result)
        self.checked.connect(self.populate)
        self.applied.connect(self.done)
        self.routed.connect(self.route_done)

    def check(self):
        from buff import audio, audio_tools
        self.refresh.setEnabled(False)
        self.apply.setEnabled(False)
        self.result.setText("Checking…")
        self.route.setEnabled(False)
        audio.background(lambda: self.checked.emit((audio_tools.report(), audio_tools.inputs())))

    def route_input(self):
        from buff import audio, audio_tools
        key = list(self.captures)[self.inputs.currentIndex()]
        self.route.setEnabled(False)
        self.refresh.setEnabled(False)
        self.apply.setEnabled(False)
        audio.background(lambda: self.routed.emit(audio_tools.route_input(key)))

    routed = Signal(bool)

    def route_done(self, ok):
        self.done(ok)
        self.apply.setEnabled(len(self.levels) >= 2)
        self.result.setText("Mic moved. Refresh to check." if ok else
                            "Refresh or select Buff clean mic in your chat app.")

    def populate(self, report):
        (note, self.levels), (self.captures, available) = report
        self.mic_available = available
        self.inputs.clear()
        for key, source in self.captures.items():
            self.inputs.addItem(f"{key[2]}  (#{key[0]})  ·  {source}")
        if not self.captures:
            self.inputs.addItem("No active mic streams")
        self.route.setEnabled(bool(self.captures) and available)
        self.route.setToolTip("" if available else "Enable Voice chat under Headset and mic first.")
        self.note.setText(note)
        for i, combo in enumerate((self.game, self.chat)):
            combo.clear()
            for key in self.levels:
                combo.addItem(f"{key[2]}  (#{key[0]})")
            combo.setCurrentIndex(i)
        self.mix.set(0)
        self.refresh.setEnabled(True)
        enough = len(self.levels) >= 2
        self.apply.setEnabled(enough)
        self.result.setText("" if enough else "Balance needs two active PipeWire playback streams.")

    def change(self):
        from buff import audio, audio_tools
        keys = list(self.levels)
        args = self.levels, keys[self.game.currentIndex()], keys[self.chat.currentIndex()], self.mix.value()
        self.refresh.setEnabled(False)
        self.apply.setEnabled(False)
        self.route.setEnabled(False)
        audio.background(lambda: self.applied.emit(audio_tools.balance(*args)))

    def done(self, ok):
        self.route.setEnabled(bool(self.captures) and self.mic_available)
        self.result.setText("Balance applied." if ok else "Choose different streams or refresh and retry.")
        self.refresh.setEnabled(True)
        self.apply.setEnabled(True)


class Recorder(QWidget):
    saved = Signal(str)

    def __init__(self):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.record = QPushButton("Record default mic (10 s max)")
        self.record.clicked.connect(self.toggle)
        self.save = QPushButton("Save clip")
        self.save.clicked.connect(self.store)
        self.cancel = QPushButton("Discard")
        self.cancel.clicked.connect(self.clear)
        self.note = QLabel()
        for w in (self.record, self.save, self.cancel, self.note):
            row.addWidget(w)
        self.proc = QProcess(self)
        self.proc.finished.connect(self.finish)
        self.proc.errorOccurred.connect(self.error)
        self.proc.readyReadStandardOutput.connect(self.read)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.stop)
        self.clear()

    def toggle(self):
        from buff import audio_tools
        if self.active:
            self.stop()
            return
        self.active = True
        self.record.setText("Stop recording")
        self.note.setText("Recording…")
        self.cancel.setEnabled(True)
        self.proc.start("parec", ["--raw", "--format=s16le", f"--rate={audio_tools.RATE}",
                                  "--channels=1", "--latency-msec=30"])
        self.timer.start(10000)

    def read(self):
        from buff import audio_tools
        chunk = bytes(self.proc.readAllStandardOutput())
        if self.active:
            self.data.extend(chunk[:audio_tools.LIMIT - len(self.data)])
            if len(self.data) >= audio_tools.LIMIT:
                self.stop()

    def stop(self):
        self.timer.stop()
        self.stopping = True
        self.proc.kill()

    def error(self, error):
        if self.active and not self.stopping:
            self.clear()
            self.note.setText("Check parec and mic access.")

    def finish(self, *_):
        if not self.active:
            return
        self.read()
        if not self.stopping or len(self.data) < 2:
            self.clear()
            self.note.setText("No recording. Check mic access.")
            return
        self.active = False
        self.record.setEnabled(False)
        self.record.setText("Stopped")
        self.note.setText("Unsaved")
        self.save.setEnabled(True)

    def store(self):
        from buff import audio_tools
        try:
            name = audio_tools.save_recording(self.data)
        except (ValueError, OSError):
            self.note.setText("Could not save.")
            return
        self.clear()
        self.saved.emit(name)

    def clear(self):
        self.active = self.stopping = False
        self.timer.stop()
        if self.proc.state() != QProcess.ProcessState.NotRunning:
            self.proc.kill()
            self.proc.waitForFinished(500)
        self.data = bytearray()
        self.record.setEnabled(True)
        self.record.setText("Record default mic (10 s max)")
        self.note.clear()
        self.save.setEnabled(False)
        self.cancel.setEnabled(False)

    def hideEvent(self, event):
        self.clear()
        super().hideEvent(event)


class AudioLive(QGroupBox):
    """The headset and mic right now: volumes, mutes and a mic level meter. These change
    straight away; they're the computer's own sound settings, not Buff's."""

    def __init__(self) -> None:
        super().__init__("Headset and mic right now")
        self.sink = self.mic = None
        f = QFormLayout(self)
        self.missing = QLabel("No headset found. Plug headphones into the controller and "
                              "switch it on.")
        self.missing.setWordWrap(True)
        f.addRow(self.missing)
        self.volume = Slider(0.0, tuning.PLAYBACK_MAX / 100,
                             lambda v: pct(v) + (" (boost)" if v > 1 else ""))
        self.volume.s.valueChanged.connect(
            lambda v: self.volume.label.setSuffix("% (boost)" if v > 100 else "%"))
        self.mute = QCheckBox("Mute the headset")
        self.mic_level = Slider(0.0, 3.0, pct)
        self.mic_mute = QCheckBox("Mute the mic")
        self.meter = QProgressBar()
        self.meter.setRange(0, 100)
        self.meter.setTextVisible(False)
        self.meter.setMaximumHeight(14)
        self.default_note = QLabel()
        self.default_note.setWordWrap(True)
        self.use_now = QPushButton("Use the headset and mic now")
        self.use_now.clicked.connect(self.make_default)
        f.addRow(explain("Headset volume", "Changes immediately. Above 100% adds software gain and may distort."), self.volume)
        f.addRow(self.mute)
        f.addRow(explain("Mic level", "How loud you are to others. Over 100% boosts a quiet "
                                      "mic (it also boosts background noise). Changes "
                                      "straight away."), self.mic_level)
        f.addRow(self.mic_mute)
        f.addRow(explain("Mic test", "Talk: the bar should move. If it doesn't, check "
                                     "the mic isn't muted."), self.meter)
        check_row = QHBoxLayout()
        self.check_button = QPushButton("Check my mic")
        self.check_button.clicked.connect(self.start_check)
        self.check_note = QLabel("")
        self.check_note.setWordWrap(True)
        check_row.addWidget(self.check_button)
        check_row.addWidget(self.check_note, 1)
        f.addRow(explain("Set it for me", "10 seconds: stay quiet for 4, then talk normally "
                         "for 6. Buff sets the mic level so you're clearly heard, and says "
                         "whether the noise filter would help."), check_row)
        self.check: dict | None = None
        f.addRow(self.default_note)
        f.addRow(self.use_now)
        f.addRow(theme.muted(QLabel("On the controller: hold the Player button and press "
                                    "d-pad up or down for volume, d-pad left to mute the mic.")))
        self.volume.s.sliderReleased.connect(lambda: self.push("volume"))
        self.volume.s.valueChanged.connect(lambda _v: self.volume.s.isSliderDown() or self.push("volume"))
        self.mic_level.s.sliderReleased.connect(lambda: self.push("mic_level"))
        self.mic_level.s.valueChanged.connect(lambda _v: self.mic_level.s.isSliderDown() or self.push("mic_level"))
        self.mute.toggled.connect(lambda on: self.push("mute"))
        self.mic_mute.toggled.connect(lambda on: self.push("mic_mute"))
        self.loading = False
        self.rec = None
        self.notifier = None
        self.level = 0.0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.refresh = QTimer(self)
        self.refresh.timeout.connect(self.read)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.read()
        self.timer.start(50)
        self.refresh.start(2000)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self.stop_meter()
        self.timer.stop()
        self.refresh.stop()

    def read(self) -> None:
        if any(w.s.isSliderDown() or w.label.hasFocus() for w in (self.volume, self.mic_level)):
            return
        from buff import audio
        mic = audio.source()
        if mic != self.mic or (self.rec and self.rec.poll() is not None):
            self.stop_meter()  # the mic changed, or its recording ended: start it afresh
        self.sink, self.mic = audio.sink(), mic
        if self.isVisible():
            self.start_meter()
        have = bool(self.sink or self.mic)
        self.missing.setVisible(not have)
        for w in (self.volume, self.mute, self.mic_level, self.mic_mute, self.meter, self.use_now):
            w.setEnabled(have)
        self.loading = True
        try:
            v = audio.volume("sink", self.sink)
            self.volume.set((v or 0) / 100)
            self.mute.setChecked(bool(audio.muted("sink", self.sink)))
            m = audio.volume("source", self.mic)
            self.mic_level.set((m or 0) / 100)
            ptt = status.read().get("ptt")
            self.mic_mute.setEnabled(bool(self.mic) and not ptt)
            self.mic_mute.setToolTip("Push to talk controls the mic" if ptt else "")
            self.mic_mute.setChecked(bool(audio.muted("source", self.mic)))
        finally:
            self.loading = False
        out, mic = audio.defaults()
        from buff import micfilter
        correct_mic = mic == self.mic or mic == micfilter.NODE
        both = out == self.sink and correct_mic
        self.use_now.setVisible(have and not both)
        if not have:
            self.default_note.setText("")
        elif both:
            self.default_note.setText("The headset and its mic are the computer's default sound devices.")
        else:
            parts = []
            if out != self.sink:
                parts.append("sound plays elsewhere by default")
            if not correct_mic:
                parts.append("programs use a different mic by default (your voice chat may "
                             "not be hearing the headset)")
            self.default_note.setText("Right now " + " and ".join(parts) + ".")

    def push(self, what: str) -> None:
        if self.loading:
            return
        from buff import audio
        sink, mic = self.sink, self.mic
        value = {"volume": round(self.volume.value() * 100), "mic_level": round(self.mic_level.value() * 100),
                 "mute": self.mute.isChecked(), "mic_mute": self.mic_mute.isChecked()}[what]
        action = {"volume": lambda: audio.set_volume("sink", sink, value),
                  "mic_level": lambda: audio.set_volume("source", mic, value),
                  "mute": lambda: audio.set_muted("sink", sink, value),
                  "mic_mute": lambda: audio.set_muted("source", mic, value)}[what]
        audio.background(action)

    def make_default(self) -> None:
        from buff import audio
        from buff import micfilter
        audio.set_defaults(self.sink, micfilter.NODE if micfilter.running() else self.mic)
        self.read()

    def start_meter(self) -> None:
        from buff import audio
        if self.rec or not self.mic:
            return
        self.rec = audio.level_meter(self.mic)
        if self.rec and self.rec.stdout:
            os.set_blocking(self.rec.stdout.fileno(), False)
            self.notifier = QSocketNotifier(self.rec.stdout.fileno(), QSocketNotifier.Type.Read, self)
            self.notifier.activated.connect(self.chunk)

    def chunk(self) -> None:
        from buff import audio
        try:
            data = os.read(self.rec.stdout.fileno(), 4096)
        except (BlockingIOError, OSError, AttributeError):
            return
        if not data:
            self.stop_meter()
            return
        self.level = max(self.level, audio.peak(data))

    def tick(self) -> None:
        self.meter.setValue(round(min(1.0, self.level * 1.6) * 100))
        if self.check is not None:
            self.check_tick()
        self.level *= 0.7

    def start_check(self) -> None:
        from buff import audio
        if not self.mic:
            self.check_note.setText("No mic found.")
            return
        self.check = {"start": time.monotonic(), "quiet": [], "talk": [],
                      "level": audio.volume("source", self.mic) or 100}
        self.check_button.setEnabled(False)

    def check_tick(self) -> None:
        from buff import audio
        c = self.check
        t = time.monotonic() - c["start"]
        if t < 4:
            self.check_note.setText(f"Stay quiet… {4 - int(t)}")
            if t > 0.8:
                c["quiet"].append(self.level)
        elif t < 10:
            self.check_note.setText(f"Now talk normally… {10 - int(t)}")
            if t > 4.5:
                c["talk"].append(self.level)
        else:
            self.check = None
            self.check_button.setEnabled(True)
            new, noisy = audio.suggest_mic(c["quiet"], c["talk"], c["level"])
            if not c["talk"] or max(c["talk"]) < 0.01:
                self.check_note.setText("Didn't hear you. Is the mic muted, or flipped up?")
                return
            audio.set_volume("source", self.mic, new)
            self.read()
            text = f"Mic level set to {new}% (was {c['level']}%)."
            if noisy:
                text += " There's background noise: the noise filter would help (below)."
            self.check_note.setText(text)

    def stop_meter(self) -> None:
        if self.notifier:
            self.notifier.setEnabled(False)
            self.notifier = None
        if self.rec:
            self.rec.terminate()
            try:
                self.rec.wait(timeout=1)
            except Exception:  # noqa: BLE001
                self.rec.kill()
            self.rec = None
        self.meter.setValue(0)


WELCOMED = tuning.CONFIG_PATH.parent / "welcomed"


def needs_welcome() -> bool:
    """First time ever: no settings saved yet, and the guide not seen."""
    return not WELCOMED.exists() and not tuning.CONFIG_PATH.exists()


REOPEN_STATE = status.RUNTIME / "buff-app-reopen.json"  # where the window was, for reopening


def code_stamp() -> tuple:
    """Which version of Buff's files is the newest: an installed update points "current"
    at a new folder; working from the source, the files themselves change."""
    here = Path(__file__).resolve().parent
    current = here.parent.parent / "current"  # .../versions/<version>/buff -> .../versions/current
    try:
        newest = current.resolve() if current.is_symlink() else None
        return newest, max(f.stat().st_mtime for f in here.glob("*.py"))
    except (OSError, ValueError):
        return None, 0.0


class WelcomeGuide(QDialog):
    """A few steps for someone new: check the controller, pick a starter setup, choose a
    Quick Menu Overlay button, set up the headset. Every step can be skipped."""

    STEPS = 5

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Welcome to Buff")
        self.setMinimumSize(round(560 * T.scale), round(420 * T.scale))
        self.pages = QStackedWidget()
        self.step = 0

        def page(title: str, text: str) -> QVBoxLayout:
            w = QWidget()
            col = QVBoxLayout(w)
            head = QLabel(f"<h2>{title}</h2>")
            col.addWidget(head)
            body = QLabel(text)
            body.setWordWrap(True)
            col.addWidget(body)
            self.pages.addWidget(w)
            return col

        col = page("Welcome to Buff",
                   "Buff makes your SCUF work properly in games on Linux: the right buttons, "
                   "rumble, the paddles and G-keys, and settings for each game. This takes "
                   "about a minute, and you can skip any step.")
        self.controller = QLabel()
        self.controller.setWordWrap(True)
        col.addWidget(self.controller)
        col.addStretch(1)

        col = page("Pick a starting point",
                   "A starter setup fills in the sticks, triggers, rumble and paddles for a "
                   "kind of game. You can change any of it later, and make different "
                   "settings for each game.")
        self.starter = QListWidget()
        item = QListWidgetItem("Keep Buff's defaults (the controller as it is)")
        item.setData(Qt.ItemDataRole.UserRole, None)
        self.starter.addItem(item)
        for name, info in presets.STARTERS.items():
            item = QListWidgetItem(info["title"])
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setToolTip(tip_text(info["about"]))
            self.starter.addItem(item)
        self.starter.setCurrentRow(0)
        col.addWidget(self.starter, 1)

        col = page("A button for the Quick Menu Overlay",
                   "In a game, this button opens a menu over the game for volume, mic, "
                   "presets, sticks, buttons and more, without leaving the game. The d-pad "
                   "moves, A picks, B goes back. Automatic uses G1.")
        self.menu_button = QComboBox()
        for b in tuning.MENU_BUTTONS:
            self.menu_button.addItem(overlay_choice(b), b)
        first = tuning.load(tuning.CONFIG_PATH).menu_button
        self.menu_button.setCurrentIndex(max(0, self.menu_button.findData(first)))
        col.addWidget(self.menu_button)
        col.addStretch(1)

        col = page("Headset",
                   "If you plug headphones into the controller, Buff can look after them.")
        self.headset = QCheckBox("Use the controller's headset and mic while the controller is "
                                 "on, and switch back when it turns off")
        self.popups = QCheckBox("Show news over the game: low battery, settings switching, "
                                "controller connected")
        self.popups.setChecked(True)
        col.addWidget(self.headset)
        col.addWidget(self.popups)
        col.addStretch(1)

        col = page("All set",
                   "A few things worth knowing:<ul>"
                   "<li><b>Test</b> shows every press, to check the buttons.</li>"
                   "<li><b>Settings</b> has a search box, and hovering a <b>(?)</b> explains "
                   "a setting.</li>"
                   "<li><b>New game profile</b> gives one game its own settings; Buff switches "
                   "to them when the game starts.</li>"
                   "<li>Buff's icon in the panel can restart or quit it.</li></ul>"
                   "Press Finish to save these choices.")
        col.addStretch(1)

        self.back = QPushButton("Back")
        self.skip = QPushButton("Skip the guide")
        self.next = QPushButton("Next")
        self.next.setObjectName("primary")
        self.back.clicked.connect(lambda: self.move(-1))
        self.next.clicked.connect(lambda: self.move(1))
        self.skip.clicked.connect(self.skip_all)
        buttons = QHBoxLayout()
        buttons.addWidget(self.skip)
        buttons.addStretch(1)
        buttons.addWidget(self.back)
        buttons.addWidget(self.next)
        self.progress = theme.muted(QLabel())
        outer = QVBoxLayout(self)
        outer.addWidget(self.pages, 1)
        outer.addWidget(self.progress)
        outer.addLayout(buttons)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.show_controller)
        self.timer.start(1500)
        self.show_controller()
        self.move(0)

    def show_controller(self) -> None:
        if not driver_active():
            text = f"{theme.dot(T.warn)} Buff's driver isn't running. Run install.sh, then open Buff again."
        else:
            note = status.read()
            c = (note.get("controllers") or [{}])[0]
            if note.get("connected") or c:
                bits = [c.get("connection") or "connected"]
                if c.get("battery") is not None:
                    bits.append(f"battery {c['battery']}%")
                text = f"{theme.dot(T.good)} Controller found ({', '.join(bits)})."
            else:
                text = (f"{theme.dot(T.muted)} Switch the controller on (wireless with the "
                        "receiver plugged in, or by cable) and it shows up here.")
        self.controller.setText(text)

    def move(self, d: int) -> None:
        if d > 0 and self.step == self.STEPS - 1:
            self.finish()
            return
        self.step = max(0, min(self.STEPS - 1, self.step + d))
        self.pages.setCurrentIndex(self.step)
        self.back.setEnabled(self.step > 0)
        self.next.setText("Finish" if self.step == self.STEPS - 1 else "Next")
        self.progress.setText(f"Step {self.step + 1} of {self.STEPS}")

    def mark_seen(self) -> None:
        try:
            WELCOMED.parent.mkdir(parents=True, exist_ok=True)
            WELCOMED.write_text("1\n")
        except OSError:
            pass

    def skip_all(self) -> None:
        self.mark_seen()
        self.reject()

    def chosen(self) -> tuning.Config:
        c = tuning.load(tuning.CONFIG_PATH)
        pick = self.starter.currentItem().data(Qt.ItemDataRole.UserRole) \
            if self.starter.currentItem() else None
        if pick:
            c = presets.starter(c, pick)
        c.menu_button = self.menu_button.currentData()
        c.switch_audio = self.headset.isChecked()
        c.popups = self.popups.isChecked()
        return c

    def finish(self) -> None:
        try:
            tuning.save(self.chosen(), tuning.CONFIG_PATH)
        except OSError as e:
            QMessageBox.warning(self, "Buff", f"Couldn't save the settings: {e}")
            return
        self.mark_seen()
        self.accept()


class StarterDialog(QDialog):
    """Pick a starter setup for a kind of game."""

    def __init__(self, parent: QWidget, keep: str | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Starter setup")
        self.choice: str | None = None
        col = QVBoxLayout(self)
        intro = QLabel("A starter setup fills in the sticks, triggers, rumble and buttons for a "
                       "kind of game. Your lights, macros and other personal settings are kept, "
                       "and you can change anything afterwards.")
        intro.setWordWrap(True)
        col.addWidget(intro)
        self.list = QListWidget()
        if keep:
            item = QListWidgetItem(keep)
            item.setData(Qt.ItemDataRole.UserRole, None)
            item.setToolTip("No starter setup: copy the settings shown now.")
            self.list.addItem(item)
        for name, info in presets.STARTERS.items():
            item = QListWidgetItem(info["title"])
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setToolTip(info["about"])
            self.list.addItem(item)
        self.about = QLabel()
        self.about.setWordWrap(True)
        self.about.setMinimumHeight(60)
        self.list.currentItemChanged.connect(self.show_about)
        self.list.itemDoubleClicked.connect(lambda _i: self.accept())
        col.addWidget(self.list)
        col.addWidget(self.about)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        col.addWidget(buttons)
        self.list.setCurrentRow(0)
        self.resize(480, 420)

    def show_about(self, item: QListWidgetItem | None) -> None:
        if item:
            self.about.setText(item.toolTip())

    def accept(self) -> None:
        item = self.list.currentItem()
        self.choice = item.data(Qt.ItemDataRole.UserRole) if item else None
        super().accept()

SPEED_TIP = ("How fast the stick moves {} in games. Below 100% is slower and finer near the "
             "centre, while a full push still reaches full speed (so wheel menus still work); "
             "above 100% reaches full speed with a smaller push. Handy for slower up/down "
             "aiming than left/right turning.")


PAGE_FIELDS = {  # which settings each page shows, for its "changed" mark and reset
    "Sticks and triggers": ("deadzone", "outer", "curve", "x_speed", "y_speed", "anti",
                            "r_deadzone", "r_outer", "r_curve", "r_x_speed", "r_y_speed",
                            "r_anti", "right_same", "swap_sticks", "t_start", "t_end", "hair"),
    "Main buttons": ("buttons:main",),
    "Extra buttons": ("buttons:extra", "hold", "double", "toggle"),
    "Shift and sniper": ("shift_button", "shift_buttons", "sniper_button", "sniper_speed",
                         "sniper_stick"),
    "Turbo and macros": ("turbo", "turbo_rate", "macros"),
    "Headset and mic": ("sidetone", "sidetone_via", "switch_audio", "chat_mic", "noise_filter", "mic_sensitivity", "voice", "voice_pitch", "volume",
                        "mic_level"),
    "Equalizer and effects": ("eq", "eq_bands", "surround", "night"),
    "Rumble": ("rumble", "min_ms", "rumble_heavy", "rumble_light", "keep_eco_off"),
    "Lights": ("light_mode", "light_colour", "light_brightness", "dim_idle", "dim_low_battery",
               "indicators"),
    "Sleep": ("sleep",),
    "Keyboard and mouse games": ("kbm", "look_speed", "flick", "turn_pixels"),
    "Desktop mode": ("mouse_speed",),
}
FIELD_NAMES = {
    "deadzone": "dead zone", "outer": "full push at", "curve": "aim feel",
    "x_speed": "left/right speed", "y_speed": "up/down speed", "anti": "skip the game's dead zone",
    "right_same": "same settings for the right stick", "t_start": "triggers start at",
    "t_end": "triggers full at", "hair": "hair triggers", "buttons:main": "main buttons",
    "buttons:extra": "extra buttons", "hold": "when held", "sidetone": "hear your own voice",
    "sidetone_via": "own voice through", "switch_audio": "use the headset while on",
    "volume": "kept volume", "mic_level": "kept mic level", "eq": "equalizer",
    "voice": "voice changer", "voice_pitch": "voice pitch",
    "eq_bands": "equalizer sliders", "min_ms": "shortest rumble", "rumble_heavy": "heavy motor",
    "rumble_light": "light motor", "keep_eco_off": "eco mode", "kbm": "keyboard and mouse mode",
}


def _field_value(c: tuning.Config, name: str):
    if name.startswith("buttons:"):
        keys = tuning.EXTRA_BUTTONS if name.endswith("extra") else MAIN_NAMES
        return {k: c.buttons.get(k, "none" if name.endswith("extra") else k) for k in keys}
    return getattr(c, name)


def changed_fields(c: tuning.Config, page: str) -> list[str]:
    """The settings on a page that aren't at Buff's defaults."""
    base = tuning.Config()
    out = []
    for name in PAGE_FIELDS.get(page, ()):
        if _field_value(c, name) != _field_value(base, name):
            key = name[2:] if name.startswith("r_") else name
            label = FIELD_NAMES.get(name) or FIELD_NAMES.get(key) or key.replace("_", " ")
            out.append(("right stick " if name.startswith("r_") else "") + label)
    return out


def reset_fields(c: tuning.Config, page: str) -> None:
    base = tuning.Config()
    for name in PAGE_FIELDS.get(page, ()):
        if name.startswith("buttons:"):
            for k, v in _field_value(base, name).items():
                c.buttons[k] = v
        else:
            setattr(c, name, copy.deepcopy(getattr(base, name)))


SHORTCUTS_TEXT = (
    "Hold the <b>Player</b> button and press: <b>G1</b> follow the running game's "
    "profile · <b>G2 / G3</b> previous / next profile · <b>G4</b> desktop mode on/off. "
    "A short buzz confirms.<br>")
NO_SHORTCUTS_TEXT = (
    "This controller has no Player button and G keys, so it has no shortcuts: switch "
    "desktop mode with the button below, the Quick Menu Overlay or the tray icon's menu.<br>")
DESKTOP_TEXT = (
    "In <b>desktop mode</b> the left stick moves the mouse, the right stick scrolls, A or RT "
    "clicks, B right-clicks, X middle-clicks, the d-pad is the arrow keys, Menu is Enter "
    "and View is Escape. Games get no gamepad input while it's on.")
NO_PICK_TEXT = "This controller has no spare button to open it with."


def fit_button_pick(combo: QComboBox, found: dict | None) -> bool:
    """Offer only buttons the controller has (the one already chosen stays). True if any
    button is left to pick."""
    view = combo.view()
    left = False
    for i in range(combo.count()):
        b = combo.itemData(i)
        there = b in ("none", tuning.AUTO_MENU) or caps.has(found, tuning.overlay_key(b))
        left |= there and b != "none"
        if hasattr(view, "setRowHidden"):
            view.setRowHidden(i, not there and i != combo.currentIndex())
    none_at = combo.findData("none")
    if none_at >= 0:
        combo.setItemText(none_at, "No button" if left else "No button: " + NO_PICK_TEXT[0].lower() + NO_PICK_TEXT[1:].rstrip("."))
    return left


class SettingsPage(QWidget):
    preview_done = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self.deadzone = Slider(0.0, 0.5, pct)
        self.outer = Slider(0.5, 1.0, pct)
        self.curve = Slider(0.3, 3.0, feel, suffix="", decimals=2)
        self.x_speed = Slider(0.25, 2.0, pct)
        self.y_speed = Slider(0.25, 2.0, pct)
        self.anti = Slider(0.0, 0.4, lambda v: "off" if v < 0.005 else pct(v))
        self.t_start = Slider(0.0, 0.9, pct)
        self.t_end = Slider(0.1, 1.0, pct)
        self.rumble = Slider(0.0, 5.0, lambda v: "off" if v == 0 else pct(v))
        self.min_ms = Slider(0.0, 300.0, lambda v: "off" if v < 1 else f"{v:.0f} ms", suffix=" ms")
        self.keep_eco_off = QCheckBox("Keep eco mode off (eco mode silences rumble; G5 toggles it)")

        for w, tip in (
                (self.deadzone, "Movement smaller than this is ignored. Raise it a little if a "
                                "stick drifts when you let go (Tools → Check my sticks measures it)."),
                (self.outer, "The stick counts as fully pushed at this point, so you don't have "
                             "to push all the way to the edge."),
                (self.curve, "Above 1: small movements are finer, for precise aiming. "
                             "Below 1: the stick responds faster near the centre."),
                (self.x_speed, SPEED_TIP.format("left and right")),
                (self.y_speed, SPEED_TIP.format("up and down")),
                (self.t_start, "How far you pull before the game sees anything. Removes a "
                               "trigger's slack at the start."),
                (self.t_end, "How far you pull to reach full. Lower it for shorter pulls."),
                (self.rumble, "100% is what the game asks for. Many games ask for light rumble, "
                              "so more can feel better."),
                (self.min_ms, "Very short rumbles can be too quick for the motors to spin up; "
                              "this makes them last at least this long.")):
            w.setToolTip(tip)
        sticks = QGroupBox("Sticks")
        f = QFormLayout(sticks)
        self.preset_rows = []
        self.right_same = QCheckBox("Link both sticks")
        self.right_same.setToolTip("Linking uses the left stick settings for both. Unlink to adjust each separately.")
        f.addRow(self.right_same)
        self.preset_side = QComboBox()
        self.preset_side.addItems(["Right stick", "Left stick"])
        f.addRow("Apply presets to", self.preset_side)
        f.addRow(self.quick_row("Aim presets", [(title, preset["tip"], preset)
                                                 for title, preset in AIM_PRESETS], self.aim_preset))
        names = {"deadzone": "Dead zone", "outer": "Full push at", "curve": "Aim feel",
                 "x_speed": "Left/right speed", "y_speed": "Up/down speed",
                 "anti": "Anti-dead zone"}
        left_heading = QLabel("Left stick")
        left_heading.setProperty("role", "accent")
        f.addRow(left_heading)
        for key in ("deadzone", "outer", "curve", "x_speed", "y_speed", "anti"):
            label = explain(names[key], HINTS[key])
            f.addRow(label, getattr(self, key))
        self.r_deadzone = Slider(0.0, 0.5, pct)
        self.r_outer = Slider(0.5, 1.0, pct)
        self.r_curve = Slider(0.3, 3.0, feel, suffix="", decimals=2)
        self.r_x_speed = Slider(0.25, 2.0, pct)
        self.r_y_speed = Slider(0.25, 2.0, pct)
        self.r_anti = Slider(0.0, 0.4, lambda v: "off" if v < 0.005 else pct(v))
        self.r_x_speed.setToolTip(SPEED_TIP.format("left and right"))
        self.r_y_speed.setToolTip(SPEED_TIP.format("up and down"))
        right_heading = QLabel("Right stick")
        right_heading.setProperty("role", "accent")
        f.addRow(right_heading)
        self.right_rows = [(explain(names[key], HINTS[key]), getattr(self, "r_" + key))
                           for key in ("deadzone", "outer", "curve", "x_speed", "y_speed", "anti")]
        for label, w in self.right_rows:
            f.addRow(label, w)
        self.sticks_form = f

        def same_changed(on: bool) -> None:
            for _, w in self.right_rows:
                self.sticks_form.setRowVisible(w, not on)
            left_heading.setText("Both sticks" if on else "Left stick")
            self.sticks_form.setRowVisible(self.preset_side, not on)
            self.sticks_form.setRowVisible(right_heading, not on)
        def link_clicked(on: bool) -> None:
            if not on:
                for key in presets.STICKS["default"]:
                    getattr(self, "r_" + key).set(getattr(self, key).value())

        self.right_same.clicked.connect(link_clicked)
        self.right_same.toggled.connect(same_changed)
        self.same_changed = same_changed
        trig = QGroupBox("Triggers")
        f = QFormLayout(trig)
        f.addRow(self.quick_row("Trigger presets", [
            ("Normal", "The whole pull, as the controller is.", "normal"),
            ("Short pull", "Full at about 60% of the pull: faster shots and throttle.", "short"),
            ("Hair trigger", "The slightest pull counts as a full pull.", "hair")],
            self.trigger_preset))
        f.addRow(explain("Starts at", "How far you pull before anything happens. Raise it if "
                                       "light touches set the trigger off."), self.t_start)
        f.addRow(explain("Full press at", "How far you pull for a full press. Lower it for "
                                          "shorter pulls."), self.t_end)
        self.hair = QCheckBox("Hair triggers (full press on a light pull)")
        f.addRow(self.hair)
        rum = QGroupBox("Rumble")
        f = QFormLayout(rum)
        f.addRow(self.quick_row("Rumble presets", [
            ("Subtle", "Half strength, lighter thuds.", "subtle"),
            ("Normal", "What the game asks for.", "normal"),
            ("Strong", "Much stronger, and quick rumbles like gunshots last long enough "
                       "to feel.", "strong")], self.rumble_preset))
        f.addRow(explain("Strength", "100% is what the game asks for. Raise it if rumble feels "
                                     "weak; all the way down turns it off."), self.rumble)
        f.addRow(explain("Shortest rumble", "Stretches very quick rumbles, like gunshots, so "
                                            "they last long enough to feel."), self.min_ms)
        self.heavy = Slider(0.0, 2.0, lambda v: "off" if v < 0.005 else pct(v))
        self.light = Slider(0.0, 2.0, lambda v: "off" if v < 0.005 else pct(v))
        f.addRow(explain("Heavy motor", "The big, slow motor: thuds, explosions, landings. "
                                        "On top of the strength above."), self.heavy)
        f.addRow(explain("Light motor", "The small, fast motor: buzzes, engines, gunfire. "
                                        "On top of the strength above."), self.light)
        f.addRow(self.keep_eco_off)

        self.combos: dict[str, QComboBox] = {}
        buttons = QGroupBox("Extra buttons: what each one presses")
        col = QVBoxLayout(buttons)
        col.addWidget(theme.muted(QLabel(
            "A button can do two things: one when you tap it, and another when you hold it "
            "for a quarter of a second. Leave <i>When held</i> on Nothing for a normal button.")))
        col.addLayout(self.quick_row("Paddle layouts", [
            ("Face buttons", "P1 Y, P2 X, P3 A, P4 B: jump, crouch, reload and swap without "
                             "taking your thumb off the right stick.", "face"),
            ("Stick clicks", "P2 left stick click, P3 right stick click: for sprint and melee "
                             "without pressing the sticks.", "sticks"),
            ("Clear paddles", "The back paddles press nothing.", "clear")], self.paddle_preset))
        grid = QGridLayout()
        col.addLayout(grid)
        self.hold_combos: dict[str, QComboBox] = {}
        self.extra_rows: dict[str, tuple[QWidget, ...]] = {}  # hidden if the controller lacks it
        for c_, head in enumerate(("", "When pressed", "When held", "", "When pressed", "When held")):
            if head:
                grid.addWidget(theme.muted(QLabel(head)), 0, c_)
        for i, name in enumerate(tuning.EXTRA_BUTTONS):
            combo = self.target_combo(EXTRA_NAMES[name])
            combo.setProperty("extra", name)
            self.combos[name] = combo
            row, base = 1 + i // 2, (i % 2) * 3
            label = QLabel(EXTRA_NAMES[name])
            grid.addWidget(label, row, base)
            grid.addWidget(combo, row, base + 1)
            hold = self.target_combo(EXTRA_NAMES[name] + " (held)")
            self.hold_combos[name] = hold
            grid.addWidget(hold, row, base + 2)
            self.extra_rows[name] = (label, combo, hold)
        self.double_combos = {}
        doubles = QGroupBox("Double tap")
        doubles_form = QFormLayout(doubles)
        description = QLabel("A double tap replaces the single tap when you press twice within 250 ms. "
                             "Only buttons with a double tap wait before sending a single tap.")
        description.setWordWrap(True)
        doubles_form.addRow(description)
        for key in self.hold_combos:
            combo = self.target_combo(EXTRA_NAMES[key] + " (double tap)")
            self.double_combos[key] = combo
            doubles_form.addRow(EXTRA_NAMES[key], combo)
            self.extra_rows[key] += (combo, doubles_form.labelForField(combo))
        col.addWidget(doubles)
        own = theme.muted(QLabel(
            "Giving G2, G3 or G4 another job stops their own one (headset volume and mute). "
            "To do that Buff has to run the controller's light, so its own lighting is "
            "copied: a fading rainbow, unless you pick another on the Lights page."))
        own.setWordWrap(True)
        col.addWidget(own)
        self.own_jobs_note = own
        self.extras_box = buttons
        self.no_extras = theme.muted(QLabel(
            "This controller has no extra buttons Buff knows about. If it has some, "
            "Tools → Check the button layout teaches Buff where they are."))
        self.no_extras.setWordWrap(True)
        self.no_extras.setVisible(False)
        col.insertWidget(0, self.no_extras)
        main_box = self.main_buttons_box()
        shift_box = self.shift_box()
        sniper_box = self.sniper_box()
        self.swap_sticks = QCheckBox("Swap left and right sticks")
        self.swap_sticks.setToolTip("Use the right stick to move and the left to aim.")
        sticks.layout().addRow(self.swap_sticks)

        self.status = QLabel()
        self.status.setWordWrap(True)
        save = QPushButton("Save")
        save.setObjectName("primary")
        save.setToolTip("Keep these settings (Ctrl+S). The driver uses them within a second.")
        save.clicked.connect(self.save)
        QShortcut(QKeySequence.StandardKey.Save, self, activated=self.save)
        self.undo = QPushButton("Undo changes")
        self.undo.setToolTip("Go back to the settings as they were last saved")
        self.undo.clicked.connect(self.undo_changes)
        reset = QPushButton("Back to defaults")
        reset.setToolTip("Show Buff's defaults (the controller exactly as it is). "
                         "Nothing changes until you Save.")
        reset.clicked.connect(self.reset)
        self.savebar = QFrame()
        self.savebar.setObjectName("savebar")
        row = QHBoxLayout(self.savebar)
        row.setContentsMargins(12, 8, 12, 8)
        row.addWidget(self.status, 1)
        row.addWidget(self.undo)
        row.addWidget(reset)
        row.addWidget(save)
        self.baseline: tuning.Config | None = None
        self.was_dirty = False

        self.profile = QComboBox()
        self.profile.activated.connect(lambda _i: self.switch_profile())
        new = QPushButton("New game profile…")
        new.clicked.connect(self.new_profile)
        self.playing = QLabel()
        self.names: dict[str, str] = {}
        self.shown_profile: str | None = None
        self.playing.setProperty("role", "muted")
        top = QHBoxLayout()
        top.addWidget(QLabel("Profile"))
        top.addWidget(self.profile, 1)
        top.addWidget(new)
        start = QPushButton("Starter setup…")
        start.setToolTip("Fill in these settings for a kind of game: shooter, racing, "
                         "action, platformer, or keyboard and mouse")
        start.clicked.connect(self.pick_starter)
        top.addWidget(start)
        more = QPushButton("Manage")
        actions = QMenu(more)
        actions.addAction("Import profile…", self.import_profile)
        actions.addAction("Export profile…", self.export_profile)
        actions.addSeparator()
        self.remove = actions.addAction("Delete profile…", self.delete_profile)
        more.setMenu(actions)
        top.addWidget(more)
        timer = QTimer(self)
        timer.timeout.connect(self.show_playing)
        timer.start(3000)

        self.rumble_box = rum
        self.audio_boxes = [AudioLive(), self.audio_box(), headset_volume_box(),
                            self.eq_box(), self.effects_box()]
        self.light_group, self.sleep_group = self.lights_box(), self.sleep_box()
        # what each needs from the controller: greyed out, with the reason, when it can't
        self.needs = [(rum, "rumble"), (self.light_group, "lights"), (self.sleep_group, "sleep"),
                      *((b, "headset") for b in self.audio_boxes[:3])]  # (the rest: any output)
        self.reasons: dict[int, QLabel] = {}
        self.caps: dict | None = None
        groups = [
            ("Buttons and sticks", [
                ("Sticks and triggers", [sticks, trig]),
                ("Main buttons", [main_box]),
                ("Extra buttons", [buttons, self.toggle_box()]),
                ("Shift and sniper", [shift_box, sniper_box]),
                ("Turbo and macros", [self.turbo_box(), self.macros_box()]),
            ]),
            ("Sound", [
                ("Headset and mic", self.audio_boxes[:3]),
                ("Equalizer and effects", self.audio_boxes[3:]),
                ("Soundboard", [self.soundboard_box()]),
                ("Audio check and balance", [AudioCheck()]),
            ]),
            ("Controller", [
                ("Rumble", [rum]),
                ("Lights", [self.light_group]),
                ("Sleep", [self.sleep_group]),
            ]),
            ("Other ways to play", [
                ("Keyboard and mouse games", [self.kbm_box()]),
                ("Desktop mode", [self.desktop_box()]),
            ]),
            ("Overlay", [
                ("Quick Menu Overlay", [quick_menu_box()]),
                ("Button History Overlay", [history_box()]),
            ]),
        ]
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setFixedWidth(round(200 * T.scale))
        self.pages = QStackedWidget()
        self.nav_page: dict[int, int] = {}  # sidebar row -> page (headings have none)
        self.nav_group: dict[int, int] = {}  # sidebar row -> its heading's row
        self.page_words: list[str] = []
        sections = []
        for heading, items in groups:
            head = QListWidgetItem(heading.upper())
            head.setFlags(Qt.ItemFlag.NoItemFlags)
            f = head.font()
            f.setBold(True)
            f.setPointSizeF(f.pointSizeF() * 0.85)
            head.setFont(f)
            self.nav.addItem(head)
            head_row = self.nav.count() - 1
            for title, boxes in items:
                self.nav.addItem("   " + title)
                self.nav_page[self.nav.count() - 1] = len(sections)
                self.nav_group[self.nav.count() - 1] = head_row
                sections.append((title, boxes))
        self.page_boxes = [boxes for _t, boxes in sections]
        for title, boxes in sections:
            inner = QWidget()
            lay = QVBoxLayout(inner)
            lay.setContentsMargins(4, 0, 8, 0)
            for b in boxes:
                lay.addWidget(b)
            lay.addStretch(1)
            scroll = QScrollArea()
            scroll.setWidget(inner)
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            self.pages.addWidget(scroll)
        for k in range(self.pages.count()):
            page = self.pages.widget(k)
            fold_descriptions(page)
            words = [sections[k][0]]
            for w in page.findChildren(QWidget):
                words.append(w.toolTip())
            for w in page.findChildren(QLabel):
                words.append(w.text())
            for w in page.findChildren(QAbstractButton):
                words.append(w.text())
            for w in page.findChildren(QGroupBox):
                words.append(w.title())
            for w in page.findChildren(QComboBox):
                words += [w.itemText(i) for i in range(w.count())]
            self.page_words.append(" ".join(words).lower())
        self.nav.currentRowChanged.connect(
            lambda row: row in self.nav_page and self.pages.setCurrentIndex(self.nav_page[row]))
        self.nav.setCurrentRow(1)
        # As wide as the longest entry (with room for a changed-setting dot and the scroll
        # bar), so no font or language cuts one off behind a sideways scroll bar.
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        side_width = max(round(200 * T.scale),
                         self.nav.sizeHintForColumn(0) + 2 * self.nav.frameWidth()
                         + self.nav.verticalScrollBar().sizeHint().width()
                         + self.nav.fontMetrics().horizontalAdvance("• ") + 8)
        self.side_width = side_width
        self.nav.setFixedWidth(side_width)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search: mic, rumble, dead zone…")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(side_width)
        self.search.textChanged.connect(self.find_setting)
        self.search.returnPressed.connect(lambda: self.find_setting(self.search.text()))
        self.page_reset = QPushButton("Reset this page")
        self.page_reset.setToolTip(tip_text(
            "Puts the settings on this page back to Buff's defaults. A dot in the list marks "
            "pages you've changed. Nothing is kept until you Save."))
        self.page_reset.clicked.connect(self.reset_page)
        # pages whose settings save straight away (no Save) have nothing to reset here
        self.nav.currentRowChanged.connect(
            lambda _row: self.page_reset.setEnabled(bool(PAGE_FIELDS.get(self.current_title()))))
        side = QVBoxLayout()
        side.addWidget(self.search)
        side.addWidget(self.nav, 1)
        side.addWidget(self.page_reset)
        body = QHBoxLayout()
        body.addLayout(side)
        body.addWidget(self.pages, 1)

        col = QVBoxLayout(self)
        col.addLayout(top)
        col.addWidget(self.playing)
        col.addLayout(body, 1)
        self.conflict_button = QPushButton()
        self.conflict_button.clicked.connect(self.review_conflicts)
        col.addWidget(self.conflict_button)
        col.addWidget(self.savebar)
        game = status.read().get("game")  # a running game with its own settings: show those
        start = game if game and game in profiles.profiles() and \
            status.choice() in (status.AUTO, game) else None
        self.fill_profiles(start)
        self.shown_profile = start
        self.show_config(tuning.load(self.current_path()))
        self.show_playing()
        picks = {w.property("overlayChoice"): w for w in self.findChildren(QComboBox, "button_pick")}
        self.menu_pick, self.history_pick = picks["menu"], picks["history"]
        dirty_timer = QTimer(self)
        dirty_timer.timeout.connect(self.check_dirty)
        dirty_timer.start(400)
        self.check_dirty()

    # ---- following the connected controller -------------------------------------------------
    def adapt(self, found: dict | None) -> None:
        """Offer only what the controller can do: hide buttons it doesn't have, grey out
        sections it can't take, with the reason. None: not known, so offer everything."""
        if found == self.caps and self.reasons:
            return
        self.caps = found
        self.sound_buttons(found)
        for name, label in self.main_labels.items():
            label.setText(main_name(name))
            label.setVisible(caps.has(found, name))
            self.main_combos[name].setVisible(caps.has(found, name))
        for name, row in self.extra_rows.items():
            for w in row:
                w.setVisible(caps.has(found, name))
        any_extras = any(caps.has(found, b) for b in tuning.EXTRA_BUTTONS)
        rows = {w for row in self.extra_rows.values() for w in row}
        for w in self.extras_box.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly):
            if w not in rows and w is not self.no_extras:
                w.setVisible(any_extras)
        self.no_extras.setVisible(not any_extras)
        self.own_jobs_note.setVisible(any_extras and caps.can(found, "own_jobs"))
        self.keep_eco_off.setVisible(caps.can(found, "eco"))
        g_keys = caps.has(found, "PROFILE") and all(caps.has(found, g) for g in ("G1", "G2", "G3", "G4"))
        self.desktop_note.setText((SHORTCUTS_TEXT if g_keys else NO_SHORTCUTS_TEXT) + DESKTOP_TEXT)
        for combo in self.findChildren(QComboBox, "button_pick"):
            left = fit_button_pick(combo, found)
            combo.setToolTip("" if left else NO_PICK_TEXT)
            combo.setEnabled(left or combo.currentData() != "none")
        said = set()  # pages that already give the reason
        for box, feature in self.needs:
            why = caps.why_not(found, feature)
            box.setEnabled(not why)
            page_no = next((k for k, boxes in enumerate(self.page_boxes) if box in boxes), None)
            show = bool(why) and page_no not in said
            if show:
                said.add(page_no)
            note = self.reasons.get(id(box))
            if note is None and why:
                parent = box.parentWidget()
                lay = parent.layout() if parent else None
                if lay is None:
                    continue
                note = QLabel()
                note.setObjectName("caps_reason")
                note.setWordWrap(True)
                lay.insertWidget(lay.indexOf(box), note)
                self.reasons[id(box)] = note
            if note is not None:
                note.setText(f"{why} The settings below are kept for controllers that can.")
                note.setVisible(show)
        # sidebar: a page with nothing this controller can use is shown dimmed
        for row, k in self.nav_page.items():
            boxes = self.page_boxes[k]
            off = bool(boxes) and all(not b.isEnabled() for b in boxes)
            item = self.nav.item(row)
            item.setData(Qt.ItemDataRole.ForegroundRole, QColor(T.muted) if off else None)
            item.setToolTip(caps.why_not(found, *{f for b, f in self.needs if b in boxes}) if off else "")

    # ---- unsaved changes ------------------------------------------------------------------
    @staticmethod
    def _same(a: tuning.Config, b: tuning.Config) -> bool:
        from dataclasses import replace
        same_globals = {f: getattr(b, f) for f in tuning.GLOBAL_FIELDS}  # saved on their own
        return replace(a, problems=[], **same_globals) == replace(b, problems=[])

    def dirty(self) -> bool:
        return self.baseline is not None and not self._same(self.gather(), self.baseline)

    def current_title(self) -> str:
        item = self.nav.currentItem()
        return item.text().strip().lstrip("• ").strip() if item else ""

    def mark_changed(self, c: tuning.Config) -> None:
        """A dot beside each page whose settings aren't the defaults."""
        for row in self.nav_page:
            item = self.nav.item(row)
            title = item.text().strip().lstrip("• ").strip()
            changes = changed_fields(c, title)
            text = ("• " if changes else "   ") + title
            if item.text() != text:
                item.setText(text)
            item.setToolTip(tip_text("Changed from the defaults: " + ", ".join(changes))
                            if changes else "")
        self.page_reset.setEnabled(bool(changed_fields(c, self.current_title())))

    def reset_page(self) -> None:
        c = self.gather()
        reset_fields(c, self.current_title())
        self.show_config(c, baseline=False)
        self.say(f"{self.current_title()}: defaults shown. Press Save to keep them.", T.muted)

    def review_conflicts(self):
        warnings = tuning.conflicts(self.gather(), self.sound_reserved)
        if not warnings:
            return
        rows = [f"{key} — {reason}" for key, reason in warnings]
        QMessageBox.information(self, "Review button assignments", "\n".join(rows) +
            "\n\nUse separate buttons for overlapping actions, or use Tap, Hold and Double tap "
            "on an extra button. Change overlay shortcuts under Settings → Overlay. "
            "You can keep intentional combinations.")

    def check_dirty(self) -> None:
        c = self.gather()
        selections = (self.menu_pick.currentData(), self.history_pick.currentData())
        if selections != self.overlay_choices:
            self.sound_buttons(self.caps)
        warnings = tuning.conflicts(c, self.sound_reserved)
        self.conflict_button.setVisible(bool(warnings))
        if warnings:
            key, reason = warnings[0]
            self.conflict_button.setText(f"Review assignments ({len(warnings)})   ·   {key} — {reason}")
        if hasattr(self, "page_reset"):
            self.mark_changed(c)
        d = self.dirty()
        self.undo.setVisible(d)
        if d != self.was_dirty:
            self.was_dirty = d
            self.savebar.setProperty("dirty", d)
            self.savebar.style().unpolish(self.savebar)
            self.savebar.style().polish(self.savebar)
            if d:
                self.say("You have unsaved changes.", T.warn)
            elif self.status.text() == "You have unsaved changes.":
                self.say("", T.muted)

    def undo_changes(self) -> None:
        if self.baseline is not None:
            self.show_config(self.baseline)
            self.say("Changes undone.", T.muted)

    def keep_or_lose(self) -> bool:
        """True if it's fine to move on: no unsaved changes, or the person says so."""
        if not self.dirty():
            return True
        answer = QMessageBox.question(
            self, "Unsaved changes", "Save the changes you made first?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Save:
            self.save()
            return not self.dirty()
        return answer == QMessageBox.StandardButton.Discard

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
        self.turbo_rate = Slider(2, 30, lambda v: f"{v:.0f} a second", suffix="/s")
        f.addRow(explain("Speed", "How many times a second a turbo button fires while you "
                                  "hold it."), self.turbo_rate)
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
        note.setProperty("role", "muted")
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
            self.say(f"Macro {m} changed: press Save to keep it.", T.accent)

    def show_macros(self) -> None:
        from buff import macros

        for m, label in self.macro_labels.items():
            text = macros.describe(self.macro_texts[m])
            label.setText(text)
            label.setProperty("role", "muted" if text == "Not set" else "")
            label.style().unpolish(label)
            label.style().polish(label)

    def kbm_box(self) -> QGroupBox:
        box = QGroupBox("Keyboard and mouse mode: for games without controller support")
        f = QFormLayout(box)
        note = QLabel(
            "Some games only work with a keyboard and mouse. With this on, the <b>left stick</b> "
            "presses W A S D to walk, the <b>right stick</b> moves the mouse to look around, "
            "<b>RT</b> clicks and <b>LT</b> right-clicks. Games get no controller sticks or "
            "triggers while it's on.<br>Best used in a game's own profile, so other games keep "
            "the normal controller.")
        note.setWordWrap(True)
        f.addRow(note)
        self.flick = QCheckBox("Flick stick • turn with the right stick using mouse input")
        self.turn_pixels = QSpinBox()
        self.turn_pixels.setRange(100, 30000)
        self.turn_pixels.setSuffix(" counts")
        self.flick.toggled.connect(self.turn_pixels.setEnabled)
        f.addRow(self.flick)
        f.addRow(explain("Full turn", "Mouse counts for a 360° turn in this game. Flick right to turn 90°, "
                         "down to turn around, or rotate along the rim."),
                 self.turn_pixels)
        self.kbm = QCheckBox("Turn on keyboard and mouse mode")
        f.addRow(self.kbm)
        self.look_speed = Slider(0.2, 3.0, pct)
        f.addRow(explain("Look speed", "How fast the right stick turns the view."), self.look_speed)
        keys_btn = QPushButton("Set the main buttons to common game keys")
        keys_btn.setToolTip("A Space (jump) · B Ctrl (crouch) · X R (reload) · Y Q · LB G · RB E (use) "
                            "· left stick click Shift (run) · right stick click V · Menu Esc · View Tab "
                            "· d-pad 1 2 3 4")
        keys_btn.clicked.connect(lambda: self.main_preset(KBM_KEYS))
        row = QHBoxLayout()
        row.addWidget(keys_btn)
        row.addStretch(1)
        f.addRow(row)
        f.addRow(theme.muted(QLabel("You can change each one afterwards under Main buttons.")))
        return box

    def aim_preset(self, preset: dict) -> None:
        both = self.right_same.isChecked()
        right = self.preset_side.currentIndex() == 0
        for key, value in presets.STICKS[preset["key"]].items():
            if both or right:
                getattr(self, "r_" + key).set(value)
            if both or not right:
                getattr(self, key).set(value)
        target = "Both sticks" if both else self.preset_side.currentText()
        self.say(f"{target} updated. Press Save to keep it.", T.muted)

    def audio_box(self) -> QGroupBox:
        box = QGroupBox("Headset settings Buff looks after")
        f = QFormLayout(box)
        self.sidetone = QComboBox()
        for text, value in (("As it is", -1), ("Off", 0), ("On, from the controller", 1),
                            ("On, through Buff (with effects)", 2),
                            ("On, direct mic (without effects)", 3)):
            self.sidetone.addItem(text, value)
        self.sidetone_level = Slider(0.01, 1.0, pct)
        self.sidetone.currentIndexChanged.connect(
            lambda _i: self.sidetone_level.setEnabled(self.sidetone.currentData() >= 1))
        f.addRow(explain("Hear your own voice", "Plays your mic quietly in the headset "
                                                 "(sidetone), so you don't shout. The "
                                                 "controller's own has no delay but is quiet; "
                                                 "through Buff is louder and includes the mic "
                                                 "boost, with a tiny delay. Direct mic skips noise filtering and "
                                                 "voice effects just for you."), self.sidetone)
        f.addRow(explain("How loud", "How loud your own voice is in the headset."),
                 self.sidetone_level)
        self.switch_audio = QCheckBox("Use the headset and its mic while the controller is on, "
                                      "and switch back when it turns off")
        f.addRow(self.switch_audio)
        self.keep_levels = QCheckBox("Keep a headset volume and mic level for these settings")
        self.keep_levels.setToolTip(tip_text(
            "Remembers the volume and mic level as they are now, and sets them whenever these "
            "settings come into use. In a game's profile, that game always starts at its own "
            "volume. Changes from the controller or Quick Menu Overlay are kept too."))
        self.kept_levels = (-1, -1)

        def keep(on: bool) -> None:
            if on and self.kept_levels == (-1, -1):
                from buff import audio
                self.kept_levels = (audio.volume("sink", audio.sink()) or 50,
                                    audio.volume("source", audio.source()) or 100)
        self.keep_levels.toggled.connect(keep)
        f.addRow(self.keep_levels)
        from buff import micfilter
        self.chat_mic = QCheckBox("Keep Buff clean mic available between voice changes")
        f.addRow(explain("Voice chat", "For Steam, Discord and game chat. Keeps the controller mic "
                         "connected through Buff even with effects off. Choose Buff clean mic in "
                         "the chat app, or Default to follow automatic device changes."), self.chat_mic)
        self.noise_filter = QCheckBox("Clean up background noise on the mic")
        f.addRow(explain("Noise filter", "Takes fans, keyboards and hum off your voice before "
                                         "anyone hears it. Programs then use \"Buff clean "
                                         "mic\"."), self.noise_filter)
        if not micfilter.available():
            self.noise_filter.setEnabled(False)
            f.addRow(self.plugin_note("The noise filter needs a sound plugin that isn't "
                                      "installed.", self.noise_filter))
        self.mic_sensitivity = Slider(0.0, 1.0, pct)
        f.addRow(explain("Mic sensitivity", "Higher lets quieter speech through the noise filter. "
                         "Lower rejects more background sounds. Mic level controls loudness."),
                 self.mic_sensitivity)
        self.noise_filter.toggled.connect(self.mic_sensitivity.setEnabled)
        self.mic_sensitivity.setEnabled(False)
        self.voice = QComboBox()
        for key, (name, _fx) in micfilter.VOICES.items():
            self.voice.addItem(name, key)
        f.addRow(explain("Voice changer", "Changes how you sound to others: Discord, games and "
                         "anything else using \"Buff clean mic\". Fun effects, not a different "
                         "person. To hear it yourself, set Hear your own voice to through Buff. "
                         "The Quick Menu Overlay can switch it mid-game."), self.voice)
        self.voice_route = QLabel()
        self.voice_route.setWordWrap(True)
        f.addRow(self.voice_route)

        def show_voice_route():
            self.voice_route.setVisible(self.voice.currentData() != "off")
            self.voice_route.setText(
                "Choose Buff clean mic in your game or chat app. " +
                ("Your headset plays the changed voice." if self.sidetone.currentData() == 2 else
                 "To hear the effect yourself, select On, through Buff under Hear your own voice."))
        self.voice.currentIndexChanged.connect(show_voice_route)
        self.sidetone.currentIndexChanged.connect(show_voice_route)
        show_voice_route()
        self.voice_pitch = Slider(0.5, 2.0, lambda v: f"{v:.2f}×", suffix="×", decimals=2)
        f.addRow(explain("Your own pitch", "For the \"Your own pitch\" voice: below 1 is "
                         "deeper, above 1 is higher."), self.voice_pitch)
        self.voice.currentIndexChanged.connect(
            lambda _i: self.voice_pitch.setEnabled(self.voice.currentData() == "custom"))
        if not micfilter.voices_available():
            self.voice.setEnabled(False)
            f.addRow(self.plugin_note("The voice changer needs a sound plugin that isn't "
                                      "installed.", self.voice))
        f.addRow(theme.muted(QLabel("These apply when you press Save, and each time the "
                                    "controller connects.")))
        return box

    def soundboard_box(self):
        from buff import micfilter
        box = QGroupBox("Soundboard")
        col = QVBoxLayout(box)
        col.addWidget(QLabel("Click a sound to preview it locally. Previews stay out of voice chat."))
        grid = QGridLayout()
        for i, name in enumerate(micfilter._clips(micfilter.BUILTIN_SOUNDS)):
            button = QPushButton("▶  " + Path(name).stem.removeprefix("Buff - "))
            button.setMinimumHeight(40)
            button.clicked.connect(lambda _, clip=name: self.preview_clip(clip))
            grid.addWidget(button, i // 3, i % 3)
        col.addLayout(grid)
        self.sound_pick = QComboBox()
        self.sound_pick.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for name in micfilter.sounds():
            self.sound_pick.addItem(Path(name).stem, name)
        line = QHBoxLayout()
        line.addWidget(self.sound_pick, 1)
        preview = QPushButton("Preview")
        preview.clicked.connect(lambda: self.preview_clip(self.sound_pick.currentData()))
        line.addWidget(preview)
        add = QPushButton("Add sounds…")
        add.clicked.connect(self.add_sounds)
        line.addWidget(add)
        folder = QPushButton("Open folder")
        folder.clicked.connect(lambda: subprocess.Popen(
            ["xdg-open", str(self.sounds_folder())], stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL))
        line.addWidget(folder)
        col.addLayout(line)
        self.recorder = Recorder()
        self.recorder.saved.connect(self.register_sound)
        col.addWidget(self.recorder)
        self.sound_note = QLabel()
        col.addWidget(self.sound_note)
        self.preview_done.connect(lambda ok: self.sound_note.setText(
            "Preview finished" if ok else "Playback failed. Check the output, file format and pw-play."))
        self.sound_key = QComboBox()
        self.sound_key.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.sound_action = QComboBox()
        self.sound_action.addItems(["Tap", "Hold", "Double tap"])
        self.sound_assign = QPushButton("Assign")
        self.sound_assign.setObjectName("primary")
        self.sound_clear = QPushButton("Clear sound")
        binding = QHBoxLayout()
        binding.addWidget(self.sound_key, 1)
        for w in (self.sound_action, self.sound_assign, self.sound_clear):
            binding.addWidget(w)
        col.addLayout(binding)
        self.binding_note = QLabel()
        self.binding_note.setTextFormat(Qt.TextFormat.PlainText)
        self.binding_note.setWordWrap(True)
        col.addWidget(self.binding_note)
        for combo in (self.sound_key, self.sound_action, self.sound_pick, self.shift_button,
                      self.sniper_button, *self.combos.values(), *self.main_combos.values(),
                      *self.hold_combos.values(), *self.double_combos.values()):
            combo.currentIndexChanged.connect(self.show_sound_binding)
        self.sound_assign.clicked.connect(lambda: self.bind_sound(False))
        self.sound_clear.clicked.connect(lambda: self.bind_sound(True))
        self.sound_buttons(None)
        hint = QLabel("Press Save to apply. For voice chat, select Buff clean mic in your game or call.")
        hint.setWordWrap(True)
        col.addWidget(hint)
        return box

    def sound_buttons(self, found):
        look = tuning.load(tuning.CONFIG_PATH)
        menu, history = tuning.overlay_key(look.menu_button), tuning.overlay_key(look.history_button)
        if menu == tuning.AUTO_MENU or (menu != "none" and not caps.has(found, menu)):
            order = ("G1", "HOME", "VIEW", "MENU", "LS", "RS", "A")
            menu = next((k for k in order if caps.has(found, k) and k != history), "none")
        if history == tuning.AUTO_MENU:
            history = "none"
        self.overlay_choices = (look.menu_button, look.history_button)
        self.sound_reserved = {menu, history}
        keep = self.sound_key.currentData()
        self.sound_key.blockSignals(True)
        self.sound_key.clear()
        for name in (*self.combos, *self.main_combos):
            if caps.has(found, name):
                self.sound_key.addItem(EXTRA_NAMES.get(name) or main_name(name), name)
        self.sound_key.setCurrentIndex(max(0, self.sound_key.findData(keep)))
        self.sound_key.blockSignals(False)
        self.show_sound_binding()

    def sound_binding(self):
        key = self.sound_key.currentData()
        if self.sound_action.currentIndex() == 2:
            return self.double_combos.get(key)
        if self.sound_action.currentIndex() == 1:
            return self.hold_combos.get(key)
        return self.combos.get(key) or self.main_combos.get(key)

    def show_sound_binding(self):
        key = self.sound_key.currentData()
        self.sound_action.setEnabled(key in self.hold_combos)
        if key not in self.hold_combos:
            self.sound_action.setCurrentIndex(0)
        combo = self.sound_binding()
        current = combo.currentData() if combo else None
        clip = self.sound_pick.currentData()
        target = tuning.SOUND_PREFIX + clip if clip else None
        hold = self.sound_action.currentIndex() != 0
        blocked = ""
        if not combo:
            blocked = "No assignable buttons."
        elif key in (self.shift_button.currentData(), self.sniper_button.currentData()):
            blocked = "This button controls Shift or Sniper. Choose another button."
        elif key in getattr(self, "sound_reserved", ()):
            blocked = "Reserved for an overlay. Change its shortcut under Settings → Overlay first."
        elif hold and key in tuning.OWN_JOBS and self.combos[key].currentData() == "none":
            blocked = "This button has a built-in action. Choose a tap action first."
        self.sound_assign.setEnabled(bool(target and not blocked and current != target))
        self.sound_clear.setEnabled(bool(current and tuning.is_sound(current)))
        replace = current != "none" or (not hold and key in tuning.OWN_JOBS)
        self.sound_assign.setText("Assigned" if current == target else "Replace" if replace else "Assign")
        text = f"Current {self.sound_action.currentText().lower()} — {combo.currentText()}" if combo else ""
        if hold:
            text += f"   ·   Tap stays {self.combos[key].currentText()}"
        self.binding_note.setText(text + ("  " + blocked if blocked else ""))

    def bind_sound(self, clear):
        self.show_sound_binding()
        if not (self.sound_clear if clear else self.sound_assign).isEnabled():
            return
        key = self.sound_key.currentData()
        target = (key if key in self.main_combos else "none") if clear else (
            tuning.SOUND_PREFIX + self.sound_pick.currentData())
        self.select(self.sound_binding(), target)
        self.check_dirty()

    def preview_clip(self, name):
        from buff import audio, micfilter
        if not name:
            return
        self.sound_pick.setCurrentIndex(self.sound_pick.findData(name))
        self.sound_note.setText("Previewing " + Path(name).stem)

        def play():
            ok = micfilter.play(name, audio.output_in_use(), to_mic=False)
            self.preview_done.emit(ok)
        if not micfilter.play_async(play):
            self.sound_note.setText("Wait for a preview to finish.")

    def sounds_folder(self) -> Path:
        from buff import micfilter
        folder = micfilter.sounds_dir()
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def add_sounds(self) -> None:
        from buff import micfilter
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Add sounds to the soundboard", str(Path.home()),
            "Sounds (" + " ".join(f"*{t}" for t in micfilter.SOUND_TYPES) + ")")
        added = 0
        for path in paths:
            src = Path(path)
            try:
                if src.suffix.lower() not in micfilter.SOUND_TYPES or src.name.startswith(".") or src.stat().st_size >= 20_000_000:
                    continue
                name = src.name
                index = 2
                while micfilter.sound_path(name) or (self.sounds_folder() / name).is_symlink():
                    name = f"{src.stem} ({index}){src.suffix}"
                    index += 1
                with src.open("rb") as source, (self.sounds_folder() / name).open("xb") as out:
                    shutil.copyfileobj(source, out)
            except OSError:
                continue
            added += 1
            self.register_sound(name)
        if paths:
            self.sound_note.setText(f"Added {added} of {len(paths)} clips. Files must be under 20 MB.")

    def register_sound(self, name):
        self.sound_pick.addItem(Path(name).stem, name)
        self.sound_pick.setCurrentIndex(self.sound_pick.count() - 1)
        for group in (self.combos, self.hold_combos, self.double_combos, self.main_combos, self.shift_combos):
            for combo in group.values():
                target = tuning.SOUND_PREFIX + name
                at = combo.findData(target)
                if at < 0:
                    combo.insertItem(combo.findData(KEY_PICK) - 1, f"Sound: {Path(name).stem}", target)
                else:
                    combo.setItemText(at, f"Sound: {Path(name).stem}")

    def plugin_note(self, text: str, enable: QWidget) -> QWidget:
        """Says a plugin is missing, with a button that installs it (asking for the
        password) and then switches `enable` on."""
        from buff import eq
        box = QWidget()
        row = QVBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        note = QLabel(f"{text} Install it with:  {eq.install_hint()}")
        note.setWordWrap(True)
        note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row.addWidget(note)
        command = eq.install_command()
        if command and shutil.which("pkexec"):
            button = QPushButton("Install it (asks for your password)")
            row.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)

            def install() -> None:
                button.setEnabled(False)
                note.setText("Installing… a password window should appear.")
                proc = QProcess(box)

                def done(code: int, _status) -> None:
                    if code == 0:
                        note.setText("Installed. You can switch it on now.")
                        button.hide()
                        for w in self.plugin_switches:
                            w.setEnabled(True)
                    else:
                        note.setText(f"It didn't install (code {code}). You can run:  "
                                     f"{eq.install_hint()}")
                        button.setEnabled(True)
                proc.finished.connect(done)
                proc.start("pkexec", command)
            button.clicked.connect(install)
        self.plugin_switches = getattr(self, "plugin_switches", []) + [enable]
        return box

    def find_setting(self, text: str) -> None:
        """Show only the pages that mention every word typed, and open the first."""
        words = text.lower().split()
        shown = set()
        for row, page in self.nav_page.items():
            hit = all(w in self.page_words[page] for w in words)
            self.nav.item(row).setHidden(not hit)
            if hit:
                shown.add(row)
        for row in range(self.nav.count()):
            if row not in self.nav_page:  # a heading: shown while any of its pages is
                self.nav.item(row).setHidden(not any(self.nav_group[r] == row for r in shown))
        if shown and self.nav.currentRow() not in shown:
            self.nav.setCurrentRow(min(shown))

    def go(self, title: str) -> None:
        """Open a settings page by its name."""
        for row in self.nav_page:
            if self.nav.item(row).text().strip().lstrip("• ").strip() == title:
                self.nav.setCurrentRow(row)

    def eq_box(self) -> QGroupBox:
        from buff import eq
        box = QGroupBox("Equalizer")
        col = QVBoxLayout(box)
        self.eq_on = QCheckBox("Use the equalizer")
        col.addWidget(self.eq_on)
        intro = theme.muted(QLabel(
            "Shapes the sound of whatever you listen on (speakers, Bluetooth headphones, the "
            "controller's headset), following you when you switch: drag a band up "
            "to make it louder, down to make it quieter. Low notes are on the left, high on "
            "the right. While it's on, sliders change the sound straight away; press Save to "
            "keep them. Switching it on or off takes effect when you press Save. Each game "
            "profile keeps its own equalizer: Footsteps for shooters, Music for the rest, "
            "switching by itself as games start."))
        intro.setWordWrap(True)
        col.addWidget(intro)
        presets = QGridLayout()
        presets.addWidget(QLabel("Presets:"), 0, 0)
        for k, name in enumerate(eq.PRESETS):
            b = QPushButton(name)
            b.clicked.connect(lambda _c=False, n=name: self.eq_preset(n))
            presets.addWidget(b, k // 4, 1 + k % 4)
        presets.setColumnStretch(5, 1)
        col.addLayout(presets)
        grid = QGridLayout()
        self.eq_sliders: list[QSlider] = []
        self.eq_values: list[QDoubleSpinBox] = []
        for i, label in enumerate(eq.LABELS):
            sl = QSlider(Qt.Orientation.Vertical)
            sl.setRange(-120, 120)
            v = number_field(sl, decimals=1)
            v.setAccessibleName(f"{label} Hz gain in dB")
            v.setToolTip(f"{label} Hz, −12 to +12 dB")
            sl.setMinimumHeight(160)
            sl.setToolTip(f"{label}Hz")
            sl.valueChanged.connect(lambda _v: self.eq_timer.start())
            name = QLabel(label + " Hz")
            name.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            grid.addWidget(v, 0, i)
            grid.addWidget(sl, 1, i, Qt.AlignmentFlag.AlignHCenter)
            grid.addWidget(name, 2, i)
            self.eq_sliders.append(sl)
            self.eq_values.append(v)
        for i in range(len(eq.LABELS)):
            grid.setColumnMinimumWidth(i, 44)
        row = QHBoxLayout()
        row.addLayout(grid)
        row.addStretch(1)
        col.addLayout(row)
        hint = theme.muted(QLabel("Hz: 31 is deep rumble, 125-250 is bass, 1k-4k is "
                                  "voices and footsteps, 8k-16k is sparkle and hiss."))
        hint.setWordWrap(True)
        col.addWidget(hint)
        self.eq_timer = QTimer(self)
        self.eq_timer.setSingleShot(True)
        self.eq_timer.setInterval(80)
        self.eq_timer.timeout.connect(self.eq_live)
        return box

    def effects_box(self) -> QGroupBox:
        from buff import eq
        box = QGroupBox("Surround and night mode")
        col = QVBoxLayout(box)
        self.surround = QCheckBox("Virtual surround: 7.1 sound in headphones")
        col.addWidget(self.surround)
        a = theme.muted(QLabel(
            "Games that support 7.1 send sound from all around you, and this places each "
            "speaker around your head, so footsteps behind you sound behind you. Games "
            "pick their speaker setup when they start, so restart a game after switching "
            "it on. Stereo sound plays as two speakers in front of you. It's made for "
            "headphones: on speakers it sounds odd."))
        a.setWordWrap(True)
        col.addWidget(a)
        self.night = QCheckBox("Night mode: loud parts quieter, quiet parts louder")
        col.addWidget(self.night)
        b = theme.muted(QLabel(
            "Explosions stop blasting your ears while footsteps and voices stay clear: good "
            "for late nights and for hearing quiet sounds."))
        b.setWordWrap(True)
        col.addWidget(b)
        if eq.plugin(eq.COMPRESSOR) is None:
            self.night.setEnabled(False)
            col.addWidget(self.plugin_note("Night mode needs a sound plugin that isn't "
                                           "installed.", self.night))
        credit = theme.muted(QLabel("Surround uses head measurements from the SADIE II "
                                    "database, University of York (Apache 2.0)."))
        credit.setWordWrap(True)
        col.addWidget(credit)
        col.addWidget(theme.muted(QLabel("These take effect when you press Save, and are kept "
                                         "for each game profile, like the equalizer.")))
        return box

    def eq_gains(self) -> list[float]:
        return [sl.value() / 10 for sl in self.eq_sliders]

    def eq_preset(self, name: str) -> None:
        from buff import eq
        for sl, g in zip(self.eq_sliders, eq.PRESETS[name]):
            sl.setValue(round(g * 10))

    def eq_live(self) -> None:
        """Let the running equalizer follow the sliders before they're saved."""
        from buff import audio, eq
        gains = self.eq_gains()
        audio.background(lambda: eq.running() and eq.set_live(gains))

    def sleep_box(self) -> QGroupBox:
        box = QGroupBox("Sleep: when the controller switches itself off")
        f = QFormLayout(box)
        note = QLabel("When it's wireless and not used for a while, the controller switches "
                      "itself off to save battery. Press the SCUF button to wake it.")
        note.setWordWrap(True)
        f.addRow(note)
        self.sleep = QComboBox()
        for text, minutes in SLEEP_CHOICES:
            self.sleep.addItem(text, minutes)
        f.addRow(explain("Switch off after", "Shorter saves battery; longer is handy for "
                                              "cutscenes and menus. This setting is stored in "
                                              "the controller, for all games."), self.sleep)
        self.sleep_now = theme.muted(QLabel())
        f.addRow(self.sleep_now)
        self.sleep.currentIndexChanged.connect(lambda _i: self.show_sleep_note())
        return box

    def show_sleep_note(self) -> None:
        players = status.read().get("controllers") or []
        wired = bool(players) and all(pl.get("connection") == "wired" for pl in players)
        self.sleep.setEnabled(not wired)
        now = players[0].get("sleep", "unknown") if players else "unknown"
        if wired:
            text = ("Connected by cable, the controller doesn't switch itself off, so this "
                    "can only be changed while it's wireless.")
            self.sleep_now.setText(text)
            return
        if now == "unknown":
            text = "Switch the controller on wirelessly to see its current setting."
        else:
            text = ("Right now it never switches itself off." if now is None
                    else f"Right now it switches itself off after {now} minute{'s' * (now != 1)}.")
        if self.sleep.currentData() == 0:
            text += " With Never, it only switches off when you hold the SCUF button or the battery runs out."
        self.sleep_now.setText(text)

    def desktop_box(self) -> QGroupBox:
        box = QGroupBox("Shortcuts and desktop mode")
        f = QFormLayout(box)
        note = QLabel(SHORTCUTS_TEXT + DESKTOP_TEXT)
        note.setWordWrap(True)
        self.desktop_note = note
        f.addRow(note)
        self.desktop_switch = QPushButton("Turn desktop mode on")
        self.desktop_switch.setToolTip(tip_text(
            "Also in the Quick Menu Overlay and the tray icon's menu."))
        self.desktop_switch.clicked.connect(self.switch_desktop)
        f.addRow(self.desktop_switch)
        timer = QTimer(box)
        timer.timeout.connect(self.show_desktop)
        timer.start(1000)
        self.show_desktop()
        self.mouse_speed = Slider(0.2, 3.0, pct)
        f.addRow(explain("Pointer speed", "How fast the left stick moves the mouse pointer."),
                 self.mouse_speed)
        return box

    def show_desktop(self) -> None:
        note = status.read()
        self.desktop_switch.setEnabled(bool(note.get("connected")))
        self.desktop_switch.setText("Turn desktop mode off" if note.get("desktop")
                                    else "Turn desktop mode on" if note.get("connected")
                                    else "Desktop mode (switch the controller on first)")

    def switch_desktop(self) -> None:
        status.ask_desktop()
        QTimer.singleShot(800, self.show_desktop)

    # ---- lights ---------------------------------------------------------------------
    def lights_box(self) -> QGroupBox:
        box = QGroupBox("Lights (the G-key strip)")
        f = QFormLayout(box)
        self.light_mode = QComboBox()
        for value, label in (("controller", "The controller's own lighting"),
                             ("rainbow", "Fading rainbow (like the controller's own)"),
                             ("colour", "One colour"),
                             ("player", "Player number (blue, red, green, yellow)"),
                             ("rumble", "Pulse with the game's rumble"),
                             ("battery", "Battery level (green, yellow, red)"),
                             ("off", "Off")):
            self.light_mode.addItem(label, value)
        self.light_mode.currentIndexChanged.connect(lambda _i: self.show_light())
        self.light_colour = "#4fc3f7"
        self.colour_button = QPushButton()
        self.colour_button.clicked.connect(self.pick_colour)
        self.light_bright = Slider(0.0, 1.0, pct)
        f.addRow("Show", self.light_mode)
        f.addRow("Colour", self.colour_button)
        f.addRow(explain("Brightness", "How bright the light strip is."), self.light_bright)
        self.dim_idle = QComboBox()
        for minutes, label in ((0, "Never"), (1, "After 1 minute"), (2, "After 2 minutes"),
                               (5, "After 5 minutes")):
            self.dim_idle.addItem(label, minutes)
        self.dim_idle.setToolTip("Dim the light to a soft glow when you haven't touched the "
                                 "controller for a while; it comes back the moment you do.")
        self.dim_low = QCheckBox("Dim when the battery is low (20% or less, not charging)")
        f.addRow("Dim when idle", self.dim_idle)
        f.addRow(self.dim_low)
        self.indicators = QCheckBox("Use the light as a signal")
        self.indicators.setToolTip(tip_text(
            "The light flashes red every few seconds while your mic is muted, glows green "
            "while you hold push to talk, and blinks red while you record a macro. Works "
            "with any light setting."))
        f.addRow(self.indicators)
        note = QLabel("Buff's colours put the controller in software mode while it's in use; "
                      "after 10 idle minutes it gets its own lighting back so it can sleep.")
        note.setWordWrap(True)
        note.setProperty("role", "muted")
        f.addRow(note)
        return box

    def show_light(self) -> None:
        own = self.light_mode.currentData() == "controller"
        self.colour_button.setEnabled(self.light_mode.currentData() in ("colour", "rumble"))
        self.light_bright.setEnabled(self.light_mode.currentData() in ("colour", "player", "rumble",
                                                                        "battery"))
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
        if self.shown_profile != self.profile.currentData() and not self.keep_or_lose():
            self.profile.setCurrentIndex(max(0, self.profile.findData(self.shown_profile)))
            return
        self.shown_profile = self.profile.currentData()
        self.remove.setEnabled(self.profile.currentData() is not None)
        self.show_config(tuning.load(self.current_path()))
        self.say(f"Showing the settings for {self.profile.currentText()}.", T.muted)

    def new_profile(self) -> None:
        dialog = GameDialog(set(profiles.profiles()), self)
        if not dialog.exec() or not dialog.choice:
            return
        appid, name = dialog.choice
        start = StarterDialog(self, keep="Start from the settings shown now")
        if not start.exec():
            return
        c = self.gather()
        if start.choice:
            c = presets.starter(c, start.choice)
        profiles.save(c, appid, name)
        self.fill_profiles(appid)
        self.show_config(tuning.load(self.current_path()))
        origin = (f"the {presets.STARTERS[start.choice]['title'].lower()} starter setup"
                  if start.choice else "the settings shown")
        self.say(f"Made a profile for {name}, starting from {origin}. Change anything, then "
                 "Save. Buff switches to it whenever the game runs.", T.good)

    def pick_starter(self) -> None:
        dialog = StarterDialog(self)
        if not dialog.exec() or not dialog.choice:
            return
        self.show_config(presets.starter(self.gather(), dialog.choice), baseline=False)
        self.say(f"Filled in the {presets.STARTERS[dialog.choice]['title'].lower()} starter "
                 f"setup for {self.profile.currentText()}. Look it over, then Save to keep it.",
                 T.good)

    def quick_row(self, label: str, choices: list, apply) -> QHBoxLayout:
        row = QHBoxLayout()
        buttons = QWidget()
        group = QHBoxLayout(buttons)
        group.setContentsMargins(0, 0, 0, 0)
        group.addWidget(theme.muted(QLabel(label)))
        compact = QPushButton(label)
        menu = QMenu(compact)
        menu.setToolTipsVisible(True)
        compact.setMenu(menu)
        for text, tip, value in choices:
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _c=False, v=value: apply(v))
            group.addWidget(b)
            menu.addAction(text, b.click).setToolTip(tip)
        row.addWidget(buttons)
        row.addWidget(compact)
        row.addStretch(1)
        self.preset_rows.append((buttons, compact))
        compact.hide()
        return row

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Keep one-click presets when they fit. Reserve room for the scroll bar,
        # group box padding and the navigation column on smaller screens.
        sidebar = min(self.side_width, max(round(164 * T.scale), self.width() - round(480 * T.scale)))
        self.nav.setFixedWidth(sidebar)
        self.search.setFixedWidth(sidebar)
        available = self.width() - sidebar - 105
        for buttons, compact in self.preset_rows:
            fits = buttons.sizeHint().width() <= available
            buttons.setVisible(fits)
            compact.setVisible(not fits)

    def trigger_preset(self, name: str) -> None:
        v = presets.TRIGGERS[name]
        self.t_start.set(v["t_start"])
        self.t_end.set(v["t_end"])
        self.hair.setChecked(v["hair"])

    def rumble_preset(self, name: str) -> None:
        v = presets.RUMBLE[name]
        self.rumble.set(v["rumble"])
        self.min_ms.set(v["min_ms"])
        self.heavy.set(v["rumble_heavy"])
        self.light.set(v["rumble_light"])

    def paddle_preset(self, name: str) -> None:
        for button, target in presets.PADDLE_LAYOUTS[name].items():
            self.select(self.combos[button], target)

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
        self.say(f"Deleted the profile for {name}.", T.muted)

    def export_profile(self) -> None:
        name = self.profile.currentText()
        safe = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in name).strip()
        start = os.path.join(os.path.expanduser("~"), f"{safe or 'buff'} - Buff profile.toml")
        path, _ = QFileDialog.getSaveFileName(self, "Export settings", start,
                                              "Buff settings (*.toml)")
        if not path:
            return
        tuning.write_file(Path(path), f"{profiles.NAME_LINE}{' '.join(name.split())}\n"
                          + tuning.render(self.gather()))
        self.say(f"Exported the settings shown to {path}.", T.good)

    def import_profile(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import settings", os.path.expanduser("~"),
                                              "Buff settings (*.toml)")
        if not path:
            return
        c = tuning.load(Path(path))
        if c.problems and any(p.startswith("couldn't read") for p in c.problems):
            self.say(f"That file isn't Buff settings: {c.problems[0]}", T.bad)
            return
        typing = tuning.keyboard_use(c)
        if typing:
            ok = QMessageBox.warning(
                self, "This file types on the keyboard",
                "These shared settings make controller buttons press keyboard keys:\n\n"
                + "\n".join(f"• {line}" for line in typing)
                + "\n\nKeys go to whatever window is in front, not just the game. Only "
                "import settings from someone you trust. Import them?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if ok != QMessageBox.StandardButton.Yes:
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
        self.say(f"Imported as the profile for {name}.{extra}", T.good)

    def show_playing(self) -> None:
        self.show_sleep_note()
        appid = profiles.running_appid()
        if not appid:
            self.playing.setText("No active game. Buff switches profiles when you launch a game.")
            return
        have = profiles.profiles()
        if appid not in self.names:
            self.names[appid] = have.get(appid) or profiles.steam_games().get(appid, f"Steam app {appid}")
        name = have.get(appid) or self.names[appid]
        self.playing.setText(f"Playing now: {name}. " + (
            "Its profile is in use." if appid in have else
            "It has no profile, so the default settings are in use."))

    def label_unassigned(self) -> None:
        """An extra button set to "nothing" in Buff may still do something: the controller's
        own job (G2-G5), or open an overlay. Say so in its menu."""
        look = tuning.load(tuning.CONFIG_PATH)
        for name, combo in getattr(self, "combos", {}).items():
            if combo.property("extra") is None:
                continue
            at = combo.findData("none")
            if at >= 0:
                combo.setItemText(at, tuning.none_label(name, look.menu_button,
                                                        look.history_button))

    def show_config(self, c: tuning.Config, baseline: bool = True) -> None:
        self.label_unassigned()
        self.deadzone.set(c.deadzone)
        self.outer.set(c.outer)
        self.curve.set(c.curve)
        self.x_speed.set(c.x_speed)
        self.y_speed.set(c.y_speed)
        self.t_start.set(c.t_start)
        self.t_end.set(c.t_end)
        self.rumble.set(c.rumble)
        self.min_ms.set(c.min_ms)
        self.keep_eco_off.setChecked(c.keep_eco_off)
        self.light_mode.setCurrentIndex(max(0, self.light_mode.findData(c.light_mode)))
        self.light_colour = c.light_colour
        self.light_bright.set(c.light_brightness)
        i = self.dim_idle.findData(round(c.dim_idle))
        if i < 0:
            self.dim_idle.addItem(f"After {c.dim_idle:g} minutes", c.dim_idle)
            i = self.dim_idle.count() - 1
        self.dim_idle.setCurrentIndex(i)
        self.dim_low.setChecked(c.dim_low_battery)
        self.indicators.setChecked(c.indicators)
        self.switch_audio.setChecked(c.switch_audio)
        self.kept_levels = (c.volume, c.mic_level)
        self.keep_levels.blockSignals(True)
        self.keep_levels.setChecked(c.volume >= 0 or c.mic_level >= 0)
        self.keep_levels.blockSignals(False)
        self.eq_on.setChecked(c.eq)
        self.surround.setChecked(c.surround)
        self.night.setChecked(c.night)
        self.chat_mic.setChecked(c.chat_mic)
        self.noise_filter.setChecked(c.noise_filter)
        self.mic_sensitivity.set(c.mic_sensitivity)
        self.mic_sensitivity.setEnabled(c.noise_filter and self.noise_filter.isEnabled())
        self.voice.setCurrentIndex(max(0, self.voice.findData(c.voice)))
        self.voice_pitch.set(c.voice_pitch)
        self.voice_pitch.setEnabled(c.voice == "custom")
        for sl, g in zip(self.eq_sliders, c.eq_bands):
            sl.blockSignals(True)
            sl.setValue(round(g * 10))
            sl.blockSignals(False)
            self.eq_values[self.eq_sliders.index(sl)].setValue(g)
        self.sidetone.setCurrentIndex(0 if c.sidetone < 0 else 1 if c.sidetone == 0
                                      else {"raw": 4, "buff": 3}.get(c.sidetone_via, 2))
        self.sidetone_level.set(c.sidetone / 100 if c.sidetone > 0 else 0.3)
        self.sidetone_level.setEnabled(c.sidetone > 0)
        i = self.sleep.findData(c.sleep)
        if i < 0:  # a value set by hand in the file: show it too
            self.sleep.addItem(f"{c.sleep} minutes", c.sleep)
            i = self.sleep.count() - 1
        self.sleep.setCurrentIndex(i)
        self.show_sleep_note()
        self.hair.setChecked(c.hair)
        for name, box in self.turbo_checks.items():
            box.setChecked(name in c.turbo)
        self.turbo_rate.set(c.turbo_rate)
        for name, box in self.toggle_checks.items():
            box.setChecked(name in c.toggle)
        self.right_same.setChecked(c.right_same)
        self.same_changed(c.right_same)
        self.r_deadzone.set(c.r_deadzone)
        self.r_outer.set(c.r_outer)
        self.r_curve.set(c.r_curve)
        self.r_x_speed.set(c.r_x_speed)
        self.r_y_speed.set(c.r_y_speed)
        self.anti.set(c.anti)
        self.r_anti.set(c.r_anti)
        self.heavy.set(c.rumble_heavy)
        self.light.set(c.rumble_light)
        self.flick.setChecked(c.flick)
        self.turn_pixels.setEnabled(c.flick)
        self.turn_pixels.setValue(c.turn_pixels)
        self.kbm.setChecked(c.kbm)
        self.look_speed.set(c.look_speed)
        self.macro_texts = {m: c.macros.get(m, "") for m in tuning.MACROS}
        self.show_macros()
        self.mouse_speed.set(c.mouse_speed)
        self.show_light()
        for name, combo in self.combos.items():
            self.select(combo, c.buttons.get(name, "none"))
        for name, combo in self.double_combos.items():
            self.select(combo, c.double.get(name, "none"))
        for name, combo in self.hold_combos.items():
            self.select(combo, c.hold.get(name, "none"))
        for name, combo in self.main_combos.items():
            self.select(combo, c.buttons.get(name, name))
        for name, combo in self.shift_combos.items():
            self.select(combo, c.shift_buttons.get(name, SAME))
        for box, value in ((self.shift_button, c.shift_button), (self.sniper_button, c.sniper_button),
                           (self.sniper_stick, c.sniper_stick)):
            box.setCurrentIndex(max(0, box.findData(value)))
        self.sniper_speed.set(c.sniper_speed)
        self.swap_sticks.setChecked(c.swap_sticks)
        if baseline:
            self.baseline = self.gather()
        if c.problems:
            self.say("Your settings file had problems: " + "; ".join(c.problems), T.warn)

    @staticmethod
    def select(combo: QComboBox, target: str) -> None:
        """Show a target in a button's menu, adding a "Key: …" entry if it's a key."""
        if target.startswith(tuning.KEY_PREFIX) and combo.findData(target) < 0:
            combo.insertItem(combo.count() - 1, key_label(target), target)
        elif tuning.is_sound(target) and combo.findData(target) < 0:  # its file has gone
            combo.insertItem(combo.count() - 1,
                             f"Sound: {target[len(tuning.SOUND_PREFIX):]} (missing)", target)
        combo.setCurrentIndex(max(0, combo.findData(target)))
        combo.setProperty("previous", combo.currentData())

    # ---- button menus -------------------------------------------------------------------
    def target_combo(self, label: str, same: bool = False) -> QComboBox:
        """A menu of what a button can press: pad buttons, macros or a keyboard key."""
        combo = QComboBox()
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(11)
        if same:
            combo.addItem("Same as normal", SAME)
        for key, text in TARGET_NAMES:
            combo.addItem(text, key)
        from buff import micfilter
        for name in micfilter.sounds():
            combo.addItem(f"Sound: {Path(name).stem}", tuning.SOUND_PREFIX + name)
        combo.insertSeparator(combo.count())
        combo.addItem("Keyboard key…", KEY_PICK)
        combo.activated.connect(lambda _i, c=combo, n=label: self.picked(c, n))
        combo.setProperty("previous", SAME if same else "none")
        return combo

    def main_buttons_box(self) -> QGroupBox:
        box = QGroupBox("Main buttons: change what they press")
        col = QVBoxLayout(box)
        presets = QHBoxLayout()
        presets.addWidget(QLabel("Quick layouts:"))
        for text, swap in (("Standard", {}),
                           ("Nintendo style (A↔B, X↔Y)", {"A": "B", "B": "A", "X": "Y", "Y": "X"}),
                           ("Swap bumpers", {"LB": "RB", "RB": "LB"})):
            b = QPushButton(text)
            b.clicked.connect(lambda _c=False, m=swap: self.main_preset(m))
            presets.addWidget(b)
        presets.addStretch(1)
        col.addLayout(presets)
        grid = QGridLayout()
        self.main_combos: dict[str, QComboBox] = {}
        self.main_labels: dict[str, QLabel] = {}
        for i, name in enumerate(MAIN_NAMES):
            combo = self.target_combo(MAIN_NAMES[name])
            self.main_combos[name] = combo
            label = QLabel(MAIN_NAMES[name])
            self.main_labels[name] = label
            grid.addWidget(label, i // 2, (i % 2) * 2)
            grid.addWidget(combo, i // 2, (i % 2) * 2 + 1)
        col.addLayout(grid)
        return box

    def main_preset(self, swap: dict[str, str]) -> None:
        for name, combo in self.main_combos.items():
            self.select(combo, swap.get(name, name))

    def holdable_combo(self) -> QComboBox:
        combo = QComboBox()
        combo.addItem("None", "none")
        for name, label in ALL_NAMES.items():
            combo.addItem(label, name)
        return combo

    def shift_box(self) -> QGroupBox:
        box = QGroupBox("Shift: hold a button for a second layout")
        col = QVBoxLayout(box)
        intro = theme.muted(QLabel(
            "While the shift button is held, the buttons below press something else. "
            "Buttons left on <i>Same as normal</i> don't change. A back paddle makes a "
            "good shift button."))
        intro.setWordWrap(True)
        row = QFormLayout()
        self.shift_button = self.holdable_combo()
        row.addRow("Shift button", self.shift_button)
        col.addWidget(intro)
        col.addLayout(row)
        grid = QGridLayout()
        self.shift_combos: dict[str, QComboBox] = {}
        for i, (name, label) in enumerate(ALL_NAMES.items()):
            combo = self.target_combo(label, same=True)
            self.shift_combos[name] = combo
            grid.addWidget(QLabel(label), i // 2, (i % 2) * 2)
            grid.addWidget(combo, i // 2, (i % 2) * 2 + 1)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        col.addLayout(grid)
        return box

    def sniper_box(self) -> QGroupBox:
        box = QGroupBox("Sniper: hold a button to slow a stick down")
        f = QFormLayout(box)
        self.sniper_button = self.holdable_combo()
        self.sniper_speed = Slider(0.1, 0.9, pct)
        self.sniper_speed.setToolTip("How much of its normal speed the stick keeps while "
                                     "the button is held")
        self.sniper_stick = QComboBox()
        for key, label in (("right", "Right stick (aiming)"), ("left", "Left stick"),
                           ("both", "Both sticks")):
            self.sniper_stick.addItem(label, key)
        f.addRow("Sniper button", self.sniper_button)
        f.addRow(explain("Speed while held", "How fast the stick moves while you hold the "
                                             "sniper button. 40% is a bit under half speed."),
                 self.sniper_speed)
        f.addRow("Which stick", self.sniper_stick)
        return box

    def picked(self, combo: QComboBox, label: str) -> None:
        if combo.currentData() != KEY_PICK:
            combo.setProperty("previous", combo.currentData())
            return
        dialog = KeyDialog(label, self)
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
                          dim_idle=self.dim_idle.currentData(),
                          dim_low_battery=self.dim_low.isChecked(),
                          indicators=self.indicators.isChecked(),
                          sleep=self.sleep.currentData(),
                          volume=self.kept_levels[0] if self.keep_levels.isChecked() else -1,
                          mic_level=self.kept_levels[1] if self.keep_levels.isChecked() else -1,
                          switch_audio=self.switch_audio.isChecked(),
                          eq=self.eq_on.isChecked(),
                          surround=self.surround.isChecked(),
                          night=self.night.isChecked(),
                          chat_mic=self.chat_mic.isChecked(),
                          noise_filter=self.noise_filter.isChecked(),
                          mic_sensitivity=self.mic_sensitivity.value(),
                          voice=self.voice.currentData() or "off",
                          voice_pitch=round(self.voice_pitch.value(), 2),
                          eq_bands=self.eq_gains(),
                          sidetone=(self.sidetone.currentData() if self.sidetone.currentData() < 1
                                    else max(1, round(self.sidetone_level.value() * 100))),
                          sidetone_via={2: "buff", 3: "raw"}.get(self.sidetone.currentData(), "controller"),
                          hair=self.hair.isChecked(),
                          turbo=[n for n, b in self.turbo_checks.items() if b.isChecked()],
                          turbo_rate=round(self.turbo_rate.value()),
                          toggle=[n for n, b in self.toggle_checks.items() if b.isChecked()],
                          right_same=self.right_same.isChecked(),
                          r_deadzone=self.r_deadzone.value(), r_outer=self.r_outer.value(),
                          r_curve=self.r_curve.value(),
                          x_speed=self.x_speed.value(), y_speed=self.y_speed.value(),
                          r_x_speed=self.r_x_speed.value(), r_y_speed=self.r_y_speed.value(),
                          anti=self.anti.value(), r_anti=self.r_anti.value(),
                          rumble_heavy=self.heavy.value(), rumble_light=self.light.value(),
                          flick=self.flick.isChecked(), turn_pixels=self.turn_pixels.value(),
                          kbm=self.kbm.isChecked(), look_speed=self.look_speed.value(),
                          macros=dict(self.macro_texts),
                          mouse_speed=self.mouse_speed.value())
        c.buttons = {n: combo.currentData() for n, combo in self.combos.items()}
        c.double = {n: combo.currentData() for n, combo in self.double_combos.items()
                    if combo.currentData() not in ("none", None)}
        c.hold = {n: combo.currentData() for n, combo in self.hold_combos.items()
                  if combo.currentData() not in ("none", None)}
        c.buttons.update({n: combo.currentData() for n, combo in self.main_combos.items()
                          if combo.currentData() != n})
        c.shift_button = self.shift_button.currentData()
        c.shift_buttons = {n: combo.currentData() for n, combo in self.shift_combos.items()
                           if combo.currentData() != SAME}
        c.sniper_button = self.sniper_button.currentData()
        c.sniper_speed = self.sniper_speed.value()
        c.sniper_stick = self.sniper_stick.currentData()
        c.swap_sticks = self.swap_sticks.isChecked()
        on_disk = tuning.load(tuning.CONFIG_PATH)  # the Quick Menu Overlay page's own
        for name in tuning.GLOBAL_FIELDS:
            setattr(c, name, copy.deepcopy(getattr(on_disk, name)))
        return c

    def save(self) -> None:
        c = self.gather()
        for m, text in c.macros.items():
            if tuning.parse_macro(text) is None:
                self.say(f"Macro {m} isn't understood: press its Edit… button to fix it.",
                         T.bad)
                return
        if c.t_end <= c.t_start:
            self.say("Triggers: 'Full at' must be above 'Start registering after'.", T.bad)
            return
        if c.outer <= c.deadzone or (not c.right_same and c.r_outer <= c.r_deadzone):
            self.say("Sticks: 'Full tilt' must be above the dead zone.", T.bad)
            return
        appid = self.profile.currentData()
        try:
            if appid:
                profiles.save(c, appid, self.profile.currentText())
            else:
                tuning.save(c)
        except OSError as e:  # a full disk, a read-only folder: say so, keep the changes
            self.say(f"Couldn't save: {e.strerror or e}. Your changes are still here; free "
                     "some space (or check ~/.config/buff can be written) and press Save again.",
                     T.bad)
            return
        self.baseline = self.gather()
        self.was_dirty = True  # so the bar's colour resets
        running = driver_active()
        game = status.read().get("game")
        if game and self.profile.currentData() is None:  # all games, while one is running
            self.say("Saved for all games. To change only the game you're playing, make it "
                     "its own profile (New profile…) so it goes back when the game closes.",
                     T.good)
            return
        self.say("Saved. The driver uses it within a second." if running else
                 "Saved. It takes effect when the driver runs.", T.good)

    def reset(self) -> None:
        self.show_config(tuning.Config(), baseline=False)
        self.say("Defaults shown: press Save to keep them.", T.muted)

    def say(self, text: str, colour: str) -> None:
        self.status.setText(text)
        self.status.setStyleSheet(f"color: {colour}; background: transparent;")


class DriftCheck(QGroupBox):
    """Measures how far each stick sits from centre when let go, and how far it reaches when
    pushed round its edge, and suggests a dead zone and a full-push point."""

    WAIT, MEASURE, EDGE = 3.0, 4.0, 8.0
    BINS = 16

    def __init__(self, main: QWidget) -> None:
        super().__init__("Stick drift check")
        self.main = main
        self.text = QLabel("Measure drift and full stick travel in 15 seconds. "
                           "Choose a controller on the Test tab first.")
        self.text.setProperty("live", True)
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
        self.listener = None

    def start(self) -> None:
        test = self.main.test
        on = test.controllers(status.read())
        pad = test.chosen(on)
        if pad and len(on) > 1:  # the driver's copy of that player's presses (two on)
            self.player, self.ids = pad["player"], pad.get("ids")
            self.latest = None
            self.listener = livefeed.Listener("drift", self.sample, self)
            self.listener.player = self.player
            if not self.listener.start():
                self.finish("Can't read this controller. Check that the driver is running.")
                return
            self.next_check = 0.0
        else:
            node = device.gamepad_hidraw()
            if node is None:
                self.finish("Connect the controller and try again.")
                return
            try:
                self.fd = os.open(node, os.O_RDONLY | os.O_NONBLOCK)
                self.decoder = device.decoder_for(node)
            except OSError as e:
                self.finish(f"Can't read the controller ({e.strerror}).")
                return
        self.began = time.monotonic()
        self.worst = {"Left": 0.0, "Right": 0.0}
        self.edge = {"Left": [0.0] * self.BINS, "Right": [0.0] * self.BINS}
        self.samples = 0
        self.start_button.setEnabled(False)
        self.apply_button.setVisible(False)
        self.timer.start(20)

    def sample(self, state):
        self.latest = state

    def tick(self) -> None:
        now = time.monotonic()
        elapsed = now - self.began
        if self.listener:
            if now >= self.next_check:
                self.next_check = now + .5
                self.listener.poke()
                if not any(c["player"] == self.player and c.get("ids") == self.ids
                           for c in TestPage.controllers(status.read())):
                    self.finish("Controller disconnected. Reconnect and try again.")
                    return
            # evdev sends changes only. A quiet stick holds its last position.
            st = self.latest
        else:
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
            st = self.decoder.parse(data) if data else None
        if elapsed < self.WAIT:
            self.text.setText(f"<b>Let go of both sticks</b> and put the controller down. "
                              f"Measuring in {self.WAIT - elapsed:.0f}…")
            return
        resting = elapsed < self.WAIT + self.MEASURE
        if st:
            for side, (x, y) in (("Left", (st.lx, st.ly)), ("Right", (st.rx, st.ry))):
                mag = math.hypot(x, y) / 32768
                if resting:
                    self.worst[side] = max(self.worst[side], mag)
                elif mag > 0.5:
                    b = int((math.atan2(y, x) + math.pi) / (2 * math.pi) * self.BINS) % self.BINS
                    self.edge[side][b] = max(self.edge[side][b], mag)
            if resting:
                self.samples += 1
        if resting:
            self.text.setText(f"Measuring… keep your hands off "
                              f"({self.WAIT + self.MEASURE - elapsed:.0f})")
            return
        if self.samples < 20:
            self.finish("The controller sent too little to measure. Is it switched on? Try again.")
            return
        if elapsed < self.WAIT + self.MEASURE + self.EDGE:
            self.text.setText(f"<b>Now roll both sticks slowly round their edges</b>, pushed all "
                              f"the way out, a few times ({self.WAIT + self.MEASURE + self.EDGE - elapsed:.0f})")
            return
        self.report()

    def report(self) -> None:
        worst = max(self.worst.values())
        if worst > .49:
            self.finish("A stick was too far from center. Let go of both sticks and try again.")
            return
        self.suggested = 0.0 if worst < 0.01 else min(0.5, math.ceil((worst + 0.01) * 100) / 100)
        result = (f"At rest, the left stick sits up to <b>{self.worst['Left']:.1%}</b> from "
                  f"centre and the right up to <b>{self.worst['Right']:.1%}</b>. ")
        if worst < 0.01:
            result += "That's excellent: no dead zone is needed."
        else:
            result += (f"A dead zone of <b>{self.suggested:.0%}</b> hides it (games apply their "
                       "own too, so you may not need any).")
        self.reach: dict[str, float | None] = {}
        for side, bins in self.edge.items():
            seen = [b for b in bins if b > 0.5]
            self.reach[side] = min(seen) if len(seen) >= self.BINS * 3 // 4 else None
        self.outer = {side: (None if r is None else 1.0 if r >= 0.97
                             else max(0.5, math.floor((r - 0.03) * 100) / 100))
                      for side, r in self.reach.items()}
        if any(r is None for r in self.reach.values()):
            result += ("<br>The sticks weren't rolled all the way round, so their reach "
                       "wasn't measured. Check again to include it.")
        else:
            result += (f"<br>Pushed to the edge, the left stick reaches at least "
                       f"<b>{min(self.reach['Left'], 1):.0%}</b> all the way round and the right "
                       f"<b>{min(self.reach['Right'], 1):.0%}</b>. ")
            if all(o == 1.0 for o in self.outer.values()):
                result += "Both reach the edge fine."
            else:
                result += (f"Setting <i>Full push at</i> to <b>{self.outer['Left']:.0%}</b> (left) "
                           f"and <b>{self.outer['Right']:.0%}</b> (right) gives you full speed.")
        self.finish(result)
        changes = self.suggested > 0 or any(o not in (None, 1.0) for o in self.outer.values())
        if changes:
            self.apply_button.setText("Apply to default profile")
            self.apply_button.setVisible(True)

    def finish(self, text: str) -> None:
        self.timer.stop()
        if self.listener:
            self.listener.stop()
            self.listener = None
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        self.text.setText(text)
        self.start_button.setEnabled(True)
        self.start_button.setText("Check again")

    def apply(self) -> None:
        if self.main.settings.dirty():
            self.text.setText("Save or undo the changes in Settings before applying these measurements.")
            return
        c = tuning.load()
        left, right = self.outer.get("Left"), self.outer.get("Right")
        if self.suggested > 0:
            c.deadzone = c.r_deadzone = self.suggested
        if left is not None and right is not None:
            if c.right_same:
                c.outer = min(left, right)
            else:
                c.outer, c.r_outer = left, right
        c.outer = max(c.outer, c.deadzone + 0.1)
        c.r_outer = max(c.r_outer, c.r_deadzone + 0.1)
        try:
            tuning.save(c)
        except OSError as e:
            self.text.setText(f"Couldn’t save the measurements ({e}).")
            return
        settings = getattr(self.main, "settings", None)
        if settings and settings.profile.currentData() is None:
            settings.show_config(c)
        self.apply_button.setVisible(False)
        self.text.setText(self.text.text() + "<br>Saved to the default settings.")


class Swatch(QPushButton):
    """A round colour button; checked shows a ring."""

    def __init__(self, colour: str, tip: str) -> None:
        super().__init__()
        self.colour = colour
        self.setToolTip(tip)
        self.setCheckable(True)
        size = round(30 * T.scale)
        self.setFixedSize(size, size)
        self.restyle()

    def restyle(self) -> None:
        ring = T.text if self.isChecked() else T.border_strong
        width = 3 if self.isChecked() else 1
        self.setStyleSheet(f"QPushButton {{ background: {self.colour}; border: {width}px solid "
                           f"{ring}; border-radius: {self.width() // 2}px; padding: 0; }}")


class AppearancePage(QWidget):
    """How the app looks. Applies straight away; nothing to save."""

    def __init__(self, main: QWidget) -> None:
        super().__init__()
        self.main = main
        self.look = theme.Appearance.load()
        box = QGroupBox("The app")
        f = QFormLayout(box)
        self.theme_box = QComboBox()
        for key, label in theme.THEMES.items():
            self.theme_box.addItem(label, key)
        self.theme_box.setCurrentIndex(self.theme_box.findData(self.look.theme))
        self.theme_box.activated.connect(lambda _i: self.change(theme=self.theme_box.currentData()))
        f.addRow("Theme", self.theme_box)
        self.size_box = QComboBox()
        for key, (label, _k) in theme.SIZES.items():
            self.size_box.addItem(label, key)
        self.size_box.setCurrentIndex(self.size_box.findData(self.look.size))
        self.size_box.activated.connect(lambda _i: self.change(size=self.size_box.currentData()))
        f.addRow("Text size", self.size_box)
        self.accents = self.swatches(theme.ACCENTS, "accent", f, "Accent colour")

        pic = QGroupBox("The controller picture")
        g = QFormLayout(pic)
        self.shell_box = QComboBox()
        for key, shell in theme.SHELLS.items():
            self.shell_box.addItem(shell.name, key)
        self.shell_box.setCurrentIndex(self.shell_box.findData(self.look.shell))
        self.shell_box.activated.connect(lambda _i: self.change(shell=self.shell_box.currentData()))
        g.addRow("Body colour", self.shell_box)
        self.rings = self.swatches(theme.RINGS, "ring", g, "Stick rings")
        self.preview = ControllerView()
        self.preview.setMinimumSize(420, 290)
        self.preview.back_row = True
        self.preview.pressed = {"A", "RB"}
        self.preview.triggers = {"LT": 0.0, "RT": 0.6}
        g.addRow(self.preview)

        reset = QPushButton("Back to Buff's look")
        reset.clicked.connect(self.reset)
        note = theme.muted(QLabel("Changes show straight away and are kept for next time."))
        row = QHBoxLayout()
        row.addWidget(note, 1)
        row.addWidget(reset)
        col = QVBoxLayout(self)
        col.addWidget(scrolling(box, pic))
        col.addLayout(row)

    def swatches(self, colours: dict[str, str], key: str, form: QFormLayout, label: str):
        row = QHBoxLayout()
        buttons = []
        for name, colour in colours.items():
            b = Swatch(colour, name)
            b.clicked.connect(lambda _c=False, c=colour: self.change(**{key: c}))
            buttons.append(b)
            row.addWidget(b)
        more = QPushButton("Other…")
        more.clicked.connect(lambda: self.pick(key, label))
        row.addWidget(more)
        if key == "ring":
            self.auto_ring = QPushButton("Auto")
            self.auto_ring.setCheckable(True)
            self.auto_ring.setToolTip("Match the controller’s original rings")
            self.auto_ring.clicked.connect(lambda: self.change(ring="auto"))
            row.addWidget(self.auto_ring)
        row.addStretch(1)
        form.addRow(label, row)
        return buttons

    def pick(self, key: str, label: str) -> None:
        initial = getattr(self.look, key)
        c = QColorDialog.getColor(QColor("#f07a2a" if initial == "auto" else initial), self, label)
        if c.isValid():
            self.change(**{key: c.name()})

    def mark(self) -> None:
        self.auto_ring.setChecked(self.look.ring == "auto")
        for buttons, value in ((self.accents, self.look.accent), (self.rings, self.look.ring)):
            for b in buttons:
                b.setChecked(b.colour.lower() == value.lower())
                b.restyle()

    def change(self, **changes) -> None:
        for k, v in changes.items():
            setattr(self.look, k, v)
        try:
            self.look.save()
        except OSError:
            pass
        theme.use(self.look)
        theme.apply()
        self.mark()

    def reset(self) -> None:
        self.look = theme.Appearance()
        for box, value in ((self.theme_box, self.look.theme), (self.size_box, self.look.size),
                           (self.shell_box, self.look.shell)):
            box.setCurrentIndex(box.findData(value))
        self.change()

    def showEvent(self, event) -> None:
        self.mark()
        super().showEvent(event)


def scrolling(*widgets: QWidget, intro: QWidget | None = None) -> QScrollArea:
    """A page of boxes, one under another, that scrolls when the window is small."""
    inner = QWidget()
    col = QVBoxLayout(inner)
    if intro:
        col.addWidget(intro)
    for w in widgets:
        col.addWidget(w)
    col.addStretch(1)
    scroll = QScrollArea()
    scroll.setWidget(inner)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    return scroll


class AdvancedPage(QWidget):
    """Builds two tabs: Tools (checks and tests) and Help (reports, updates, version)."""

    def __init__(self, main: MainWindow) -> None:
        super().__init__()
        self.main = main
        checks = QGroupBox("Button layout and hidden buttons")
        c = QVBoxLayout(checks)
        text = QLabel(
            "These read the controller the way Linux sees it, so the driver pauses while one "
            "is open and starts again when you close it.<br><br>"
            "<b>Check the button layout:</b> press each control when it lights up. It "
            "teaches Buff a controller it doesn't know yet (another SCUF model, or new "
            "firmware); on one it knows, it's just a check.<br>"
            "<b>Find hidden buttons:</b> records what the paddles and side buttons send, for "
            "reporting a problem.")
        text.setWordWrap(True)
        b1 = QPushButton("Check the button layout")
        b1.clicked.connect(lambda: main.open_tool("map"))
        b2 = QPushButton("Find hidden buttons")
        b2.clicked.connect(lambda: main.open_tool("discover"))
        row = QHBoxLayout()
        row.addWidget(b1)
        row.addWidget(b2)
        c.addWidget(text)
        c.addLayout(row)
        self.pins_box = QGroupBox("Settings for each controller")
        QVBoxLayout(self.pins_box)
        self.show_pins()
        self.find_box = FindBox()
        self.drift = DriftCheck(main)
        self.tools = scrolling(self.drift, checks, self.pins_box, self.find_box,
                               backup_box(), self.rumble_box())

        check = QCheckBox("Check for new versions of Buff (once a day, asks GitHub; nothing "
                          "about you is sent)")
        check.setChecked(updates.enabled())
        check.toggled.connect(updates.set_enabled)
        about_box = QGroupBox("About")
        a = QVBoxLayout(about_box)
        about = QLabel(
            f"<b>Buff {__version__}</b> · free and open source (MIT) · "
            f"{theme.link('https://github.com/BreakingBald101/Buff', 'project page')} · "
            f"{theme.link('https://github.com/BreakingBald101/Buff#readme', 'guide')}<br>"
            "Not made by or affiliated with SCUF or Corsair.")
        about.setOpenExternalLinks(True)
        about.setWordWrap(True)
        main.sponsor_label = QLabel()
        main.sponsor_label.setOpenExternalLinks(True)
        main.sponsor_label.setWordWrap(True)
        main.sponsor_label.setVisible(False)  # shown once the project has Sponsors set up
        from buff import autoupdate
        auto = QCheckBox("Update Buff automatically (only while you're not playing; you get a "
                         "notification when it's done)")
        possible, why = autoupdate.can_update()
        auto.setChecked(possible and autoupdate.enabled())
        auto.setEnabled(possible)
        if not possible:
            auto.setToolTip(why)

        def auto_changed(on: bool) -> None:
            autoupdate.set_enabled(on)
            if on and not check.isChecked():
                check.setChecked(True)  # it needs the version check
        auto.toggled.connect(auto_changed)
        check.toggled.connect(lambda on: None if on else auto.setChecked(False))
        a.addWidget(about)
        a.addWidget(check)
        a.addWidget(auto)
        if not possible:
            a.addWidget(theme.muted(QLabel(why)))
        a.addWidget(main.sponsor_label)
        guide = QPushButton("Show the welcome guide")
        guide.clicked.connect(lambda: guide.window().welcome())
        guide_box = QGroupBox("New to Buff?")
        QVBoxLayout(guide_box).addWidget(guide)
        self.help = scrolling(guide_box, self.record_box(), self.report_box(), about_box)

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

    def show_pins(self) -> None:
        """Settings per controller: one can keep a profile of its own (a friend's SCUF, a
        kid's), whatever game runs; the rest follow the game. Built afresh each time."""
        old = getattr(self, "pins_inner", None)
        if old is not None:  # one widget out, a new one in
            self.pins_box.layout().removeWidget(old)
            old.hide()
            old.deleteLater()
        self.pins_inner = QWidget()
        col = QVBoxLayout(self.pins_inner)
        col.setContentsMargins(0, 0, 0, 0)
        self.pins_box.layout().addWidget(self.pins_inner)
        here = {}
        for c in status.read().get("controllers") or []:
            if isinstance(c, dict) and isinstance(c.get("ids"), str) and c.get("connection"):
                here[c["ids"]] = c.get("name") or c["ids"]
        pinned = {k: v for k, v in pins.pins().items() if is_scuf_ids(k.split("@")[0])}
        local = pins.pins(pins.local_path())
        for c in status.read().get("controllers") or []:
            key = c.get("instance")
            if key and c.get("ids") in here:
                here[key] = f"Player {c['player']} · {here[c['ids']]}"
                if key in local:
                    pinned[key] = local[key]
        for ids in list(pinned):
            here.setdefault(ids, f"{model_name(ids)} (off)")
        hint = QLabel("Normally every controller uses the settings of the game that's running. "
                      "Give a model its own profile, or override it for one connected player. "
                      "A choice for one controller follows it when it reconnects.")
        hint.setWordWrap(True)
        col.addWidget(theme.muted(hint))
        if not here:
            col.addWidget(theme.muted(QLabel("Switch a controller on to choose its settings.")))
            return
        games = profiles.profiles()
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setColumnStretch(3, 1)
        for r, (ids, name) in enumerate(sorted(here.items())):
            label = QLabel()
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setText(name)
            grid.addWidget(label, r, 0)
            grid.addWidget(theme.muted(QLabel("This controller" if "@" in ids else "Model")), r, 1)
            pick = QComboBox()
            if "@" in ids:
                pick.addItem("Use model default", "")
            pick.addItem("Follow the game", "auto" if "@" in ids else "")
            for pid, game in games.items():
                pick.addItem(f"Always: {game}", pid)
            if pinned.get(ids) and pick.findData(pinned[ids]) < 0:
                pick.addItem("Always: a deleted profile", pinned[ids])
            pick.setCurrentIndex(max(0, pick.findData(pinned.get(ids, ""))))
            pick.currentIndexChanged.connect(lambda _i, i=ids, c=pick: self.pin(i, c.currentData()))
            grid.addWidget(pick, r, 2)
        col.addLayout(grid)

    def pin(self, ids: str, profile: str) -> None:
        try:
            pins.pin(ids, profile or None, pins.local_path() if "@" in ids else None)
        except OSError as exc:
            QMessageBox.warning(self.pins_inner, "Profile not saved", str(exc))

    def rumble_box(self) -> QGroupBox:
        box = QGroupBox("Rumble")
        box.setProperty("needs_grey", "rumble")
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


class PlayerStatus(QFrame):
    """One player's connection, power and signal stay together across tabs."""

    def __init__(self):
        super().__init__()
        self.setObjectName("playerStatus")
        grid = QGridLayout(self)
        grid.setContentsMargins(12, 6, 12, 6)
        grid.setVerticalSpacing(0)
        self.name = QLabel()
        self.name.setTextFormat(Qt.TextFormat.PlainText)
        self.name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.player = QLabel()
        self.player.setProperty("role", "accent")
        self.connection = theme.muted(QLabel())
        grid.addWidget(self.player, 0, 0)
        grid.addWidget(self.name, 0, 1)
        grid.addWidget(self.connection, 0, 2)
        grid.setColumnStretch(1, 1)
        row = QHBoxLayout()
        row.setSpacing(5)
        self.icon, self.power = QLabel(), QLabel()
        self.bars, self.signal = QLabel(), QLabel()
        for w in (self.icon, self.power, self.bars, self.signal):
            row.addWidget(w)
        row.insertSpacing(2, 8)
        row.addStretch()
        grid.addLayout(row, 1, 0, 1, 3)

    def show_player(self, c):
        from buff import batteryicon
        self.player.setText(f"P{c['player']}")
        self.name.setText(c.get("name") or "Controller")
        self.name.setToolTip(self.name.text())
        self.connection.setText(connection_word(c))
        state, why = batteryicon.state_of(c)
        level = c.get("battery")
        self.icon.setPixmap(batteryicon.pixmap(level, state, True, 24))
        self.power.setText(f"{level}%" if level is not None else "—")
        for w in (self.power, self.icon):
            w.setToolTip(battery_text(c) + " " + why if level is not None else why or "Battery unavailable")
        wireless = c.get("connection") == "wireless"
        for w in (self.bars, self.signal):
            w.setVisible(wireless)
        if wireless:
            sig = c.get("signal")
            self.bars.setPixmap(batteryicon.signal_pixmap(sig["bars"] if sig else None, 20))
            self.signal.setText(sig["words"] if sig else "Checking…")
            for w in (self.bars, self.signal):
                w.setToolTip(signal_tip(c))


def signal_tip(c):
    sig = c.get("signal")
    if not sig:
        return "Buff is measuring response times."
    tip = f"Wireless signal: {sig['words']}."
    if sig.get("ms") is not None:
        tip += f" Response time about {sig['ms']} ms."
    tip += f" Missed {sig['missed']} of the last {sig['of']} checks."
    if sig["bars"] < 3:
        tip += " Try moving closer to the receiver."
    if c.get("dropouts"):
        tip += f" Recent dropouts: {c['dropouts']}."
    return tip


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Buff")
        self.resize(1040, 860)
        try:  # the size and place it had last time
            from buff.files import read_json
            g = read_json(theme.WINDOW_PATH)
            self.resize(max(640, min(4000, int(g["w"]))), max(480, min(3000, int(g["h"]))))
        except (ValueError, KeyError, TypeError):
            pass
        self.driver_label = QLabel()
        # a long line is cut off (whole in its tooltip) rather than widening the window
        self.driver_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.driver_label.setMinimumWidth(120)
        top = QHBoxLayout()
        top.setSpacing(10)
        logo = QLabel()
        logo.setPixmap(QIcon(ICON).pixmap(34, 34))
        top.addWidget(logo)
        brand = QLabel("Buff")
        brand.setObjectName("brand")
        top.addWidget(brand)
        top.addSpacing(8)
        top.addWidget(self.driver_label, 1)
        actions = QPushButton("Driver")
        menu = QMenu(actions)
        menu.setToolTipsVisible(True)
        self.driver_button = menu.addAction("Stop driver", self.toggle_driver)
        self.restart_button = menu.addAction("Restart Buff", self.restart_buff)
        self.restart_button.setToolTip("Restart the driver, tray and overlay. Input pauses briefly.")
        menu.addSeparator()
        self.quit_button = menu.addAction("Quit Buff", self.quit_buff)
        self.quit_button.setToolTip("Stop the driver, tray and overlay. " + device.stopped_effect())
        actions.setMenu(menu)
        # The battery at a glance: level, charging, full, draining, or a charging problem.
        self.power_icon = QLabel()
        self.power_text = QLabel()
        self.signal_icon = QLabel()  # wireless only: how good the connection is
        self.signal_text = QLabel()
        self.connection = QLabel()
        self.connection.setObjectName("connection")
        self.connection.setVisible(False)
        top.addWidget(self.connection)
        for w in (self.power_icon, self.power_text, self.signal_icon, self.signal_text):
            top.addWidget(w)
            w.setVisible(False)
        self.off_button = QPushButton("Switch off")
        self.off_button.setToolTip(tip_text(
            "Switches the wireless controllers off, about 5 seconds after each is put "
            "down. Press its SCUF button to switch it on again. Wireless only: on the cable, USB keeps it on."))
        self.off_button.clicked.connect(self.switch_off)
        self.off_button.setVisible(False)
        top.addWidget(self.off_button)
        top.addWidget(actions)
        tabs = QTabWidget()
        tabs.setObjectName("mainTabs")
        tabs.tabBar().setObjectName("mainNav")
        self.tabs = tabs
        self.test = TestPage()
        tabs.addTab(self.test, "Test")
        self.settings = SettingsPage()
        tabs.addTab(self.settings, "Settings")
        self.appearance = AppearancePage(self)
        self.test.mirrors.append(self.appearance.preview)  # the same controller there too
        tabs.addTab(self.appearance, "Appearance")
        self.advanced = AdvancedPage(self)
        self.test.check_sticks.clicked.connect(self.check_drift)
        self.test.view.interactive = True
        self.test.view.setToolTip("Click a button to edit its mapping in the selected settings profile.")
        self.test.view.clicked.connect(self.map_button)
        fold_descriptions(self.advanced.tools)
        fold_descriptions(self.advanced.help)
        tabs.addTab(self.advanced.tools, "Tools")
        tabs.addTab(self.advanced.help, "Help and reports")
        self.update_label = QLabel()
        self.update_label.setOpenExternalLinks(True)
        self.update_label.setVisible(False)
        self.update_label.setProperty("role", "accent")
        self.stale = QFrame()
        self.stale.setObjectName("savebar")
        stale_row = QHBoxLayout(self.stale)
        stale_row.setContentsMargins(12, 6, 12, 6)
        stale_row.addWidget(QLabel("Buff was updated. This window reopens by itself to show "
                                   "what's new once nothing is unsaved, or now:"), 1)
        reopen = QPushButton("Reopen")
        reopen.clicked.connect(self.reopen)
        stale_row.addWidget(reopen)
        self.stale.setVisible(False)
        self.code_stamp = code_stamp()
        self.new_code_seen: tuple | None = None  # new files noticed, waiting for them to settle
        self.file_seen: tuple | None = None  # (file, when changed) of the settings on show
        col = QVBoxLayout()
        col.addLayout(top)
        self.players_bar = QWidget()
        self.players_grid = QGridLayout(self.players_bar)
        self.players_grid.setContentsMargins(0, 0, 0, 0)
        self.player_tiles = []
        self.players_bar.hide()
        col.addWidget(self.players_bar)
        col.addWidget(self.stale)
        col.addWidget(self.update_label)
        col.addWidget(tabs, 1)
        col.setContentsMargins(16, 12, 16, 12)
        col.setSpacing(12)
        root = QWidget()
        root.setLayout(col)
        self.setCentralWidget(root)
        self.tool: ToolWindow | None = None
        self.resume_driver = False
        timer = QTimer(self)
        timer.timeout.connect(self.show_driver)
        timer.timeout.connect(self.check_stale)
        timer.start(2000)
        self.show_driver()
        self.newer: list[str] = []
        self.sponsor: list[str] = []

        def look() -> None:
            self.newer.append(updates.latest() or "")
            self.sponsor.append(updates.sponsor_page() or "")
        threading.Thread(target=look, daemon=True).start()
        QTimer.singleShot(8000, self.show_update)

    def check_stale(self) -> None:
        """Buff updated underneath: reopen by itself, back on the same tab and page, unless
        there are unsaved settings or a window is open (then a bar offers it)."""
        self.check_settings_file()
        now = code_stamp()
        if now == self.code_stamp or self.stale.isVisible():
            return
        if self.new_code_seen != now:  # wait one more check: files may still be arriving
            self.new_code_seen = now
            return
        if self.settings.dirty() or QApplication.activeModalWidget() is not None \
                or QApplication.activePopupWidget() is not None:
            self.stale.setVisible(True)
            return
        self.reopen(asked=True)

    def map_button(self, key):
        page = self.settings
        combo = page.main_combos.get(key) or page.combos.get(key)
        if combo is None:
            return
        self.tabs.setCurrentWidget(page)
        page.search.clear()
        page.go("Main buttons" if key in page.main_combos else "Extra buttons")
        page.pages.currentWidget().ensureWidgetVisible(combo)
        combo.setFocus()
        if key in page.sound_reserved:
            page.say("This button is an overlay shortcut. Change the shortcut under Settings → Overlay first.", T.warn)
        elif combo.isVisible():
            combo.showPopup()

    def check_drift(self):
        self.tabs.setCurrentWidget(self.advanced.tools)
        drift = self.advanced.drift
        self.advanced.tools.ensureWidgetVisible(drift)
        if not drift.timer.isActive():
            drift.start()

    def check_settings_file(self) -> None:
        """Settings changed elsewhere (the Quick Menu Overlay, a shortcut on the controller):
        show them, unless there are unsaved changes here."""
        path = Path(self.settings.current_path())
        try:
            seen = (str(path), path.stat().st_mtime)
        except OSError:
            return
        before, self.file_seen = self.file_seen, seen
        if before is None or before[0] != seen[0] or before == seen:
            return
        if self.settings.dirty():
            self.settings.say("These settings were changed elsewhere (the Quick Menu Overlay?). "
                              "Saving keeps yours.", T.warn)
            return
        self.settings.show_config(tuning.load(path))

    def reopen(self, asked: bool = False) -> None:
        if not asked and self.settings.dirty() and QMessageBox.question(
                self, "Reopen Buff", "You have unsaved settings. Reopen anyway and lose them?") \
                != QMessageBox.StandardButton.Yes:
            return
        g = self.geometry()
        state = {"tab": self.tabs.currentIndex(), "page": self.settings.nav.currentRow(),
                 "profile": self.settings.profile.currentData(),
                 "size": [g.width(), g.height()], "max": self.isMaximized(),
                 "minimized": self.isMinimized()}
        try:
            REOPEN_STATE.write_text(json.dumps(state))
        except OSError:
            pass
        env = os.environ.copy()
        env.setdefault("PYTHONPATH", str(Path(__file__).resolve().parent.parent))
        subprocess.Popen(["sh", "-c", f"sleep 1; exec {shlex.quote(sys.executable)} -m buff.ui"],
                         env=env, start_new_session=True)
        QApplication.quit()

    def restore(self) -> None:
        """Back where it was before reopening by itself."""
        from buff.files import read_json
        state = read_json(REOPEN_STATE)
        REOPEN_STATE.unlink(missing_ok=True)
        if not state:  # not reopening by itself (or the note was damaged)
            return
        try:
            if state.get("profile") is not None:
                at = self.settings.profile.findData(state["profile"])
                if at >= 0:
                    self.settings.profile.setCurrentIndex(at)
            if 0 <= state.get("page", -1) < self.settings.nav.count():
                self.settings.nav.setCurrentRow(state["page"])
            self.tabs.setCurrentIndex(int(state.get("tab", 0)))
            w, h = state.get("size", [0, 0])
            if w and h and not state.get("max"):
                self.resize(int(w), int(h))
        except (TypeError, ValueError):
            pass
        self.reopened_state = state

    def welcome(self) -> None:
        if WelcomeGuide(self).exec():
            path = self.settings.profile.currentData() if hasattr(self.settings, "profile") else None
            if path in (None, str(tuning.CONFIG_PATH), tuning.CONFIG_PATH):
                self.settings.show_config(tuning.load(tuning.CONFIG_PATH))
            self.settings.say("Welcome! Your choices are saved.", T.good)

    def show_update(self) -> None:
        page = self.sponsor[0] if self.sponsor else ""
        if page:
            self.sponsor_label.setText(
                f"Buff is free and made in spare time. If it's useful to you, you can "
                f"{theme.link(page, 'support it on GitHub Sponsors')}.")
            self.sponsor_label.setVisible(True)
        tag = self.newer[0] if self.newer else ""
        if tag:
            self.update_label.setText(
                f"A new version of Buff is out ({tag}; you have {__version__}): "
                f"{theme.link(updates.PAGE, 'see what is new')}, then "
                "get it and run install.sh again. Your settings are kept.")
            self.update_label.setVisible(True)

    def adapt(self, found: dict | None) -> None:
        """Follow the connected controller everywhere (see SettingsPage.adapt)."""
        if getattr(self, "adapted", "unset") == found:
            return
        self.adapted = found
        self.settings.adapt(found)
        self.test.fallback = found  # (the Test tab draws the controller it shows as itself)
        self.test.connect()
        for w in self.findChildren(QWidget):
            need = w.property("needs")
            if need:
                w.setVisible(caps.can(found, need))
            need = w.property("needs_grey")
            if need and isinstance(w, QGroupBox):
                title = w.property("own_title") or w.title()
                w.setProperty("own_title", title)
                why = caps.why_not(found, need)
                w.setEnabled(not why)
                w.setTitle(f"{title}: {why[0].lower()}{why[1:].rstrip('.')}" if why else title)

    def show_driver(self) -> None:
        if not driver_installed():
            self.driver_label.setText(f"{theme.dot(T.warn)} Driver not installed "
                                      "(run install.sh)")
            self.driver_button.setVisible(False)
            self.show_power({})
            self.connection.setVisible(False)
            self.off_button.setVisible(False)
            return
        on = driver_active()
        note = status.read() if on else {}
        self.show_power(note)
        self.show_connection(note)
        if hasattr(self, "find_box"):  # (built with the Tools tab)
            self.find_box.show_note(note)
        self.adapt(caps.current(note))
        here = tuple(sorted((c["ids"], c.get("player", 0), c.get("binding", "")) for c in note.get("controllers") or []
                            if isinstance(c, dict) and c.get("connection") and isinstance(c.get("ids"), str)))
        if here != getattr(self, "controllers_here", None):
            self.controllers_here = here
            self.advanced.show_pins()
        self.off_button.setVisible(bool(note.get("connected")) and bool(self.switchable(note)))
        if on:
            count = len(note.get("controllers") or [])
            summary = (f"{count} controllers connected" if count > 1 else
                       "Connected" if note.get("connected") else "Waiting for a controller")
            if note.get("profile"):
                summary += "  ·  " + str(note.get("profile_name") or note["profile"])
            self.driver_label.setText(f"{theme.dot(T.good)}  {summary}")
            tip = "Driver running. Games see a standard Xbox pad." + controller_summary(note)
        else:
            self.driver_label.setText(f"{theme.dot(T.muted)}  Driver stopped")
            tip = device.stopped_effect()
        firmware = [f"P{c.get('player', 1)} {c['firmware']}" for c in
                    status.read().get("controllers") or [] if c.get("firmware")] if on else []
        if firmware:
            tip += "\nController firmware: " + (firmware[0].split(" ", 1)[1]
                                                 if len(firmware) == 1 else ", ".join(firmware))
        self.driver_label.setToolTip(tip)
        self.driver_button.setText("Stop driver" if on else "Start driver")
        self.driver_button.setVisible(True)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "player_tiles"):
            self.layout_players()

    def layout_players(self):
        count = len(self.player_tiles)
        columns = min(count, max(1, int((self.width() - 32) / (228 * T.scale))))
        if (count, columns) == getattr(self, "_tile_layout", None):
            return
        self._tile_layout = count, columns
        for i, tile in enumerate(self.player_tiles):
            self.players_grid.removeWidget(tile)
            self.players_grid.addWidget(tile, i // columns, i % columns)
        for i in range(self.players_grid.columnCount()):
            self.players_grid.setColumnStretch(i, int(i < columns))

    def show_power(self, note: dict) -> None:
        from buff import battery, batteryicon
        players = TestPage.controllers(note) if note.get("connected") else []
        multiple = len(players) > 1
        tiles = players if multiple else []
        while len(self.player_tiles) > len(tiles):
            old = self.player_tiles.pop()
            self.players_grid.removeWidget(old)
            old.hide()
            old.deleteLater()
        while len(self.player_tiles) < len(tiles):
            self.player_tiles.append(PlayerStatus())
        for tile, player in zip(self.player_tiles, tiles):
            tile.show_player(player)
        self.layout_players()
        self.players_bar.setVisible(multiple)
        pick = players[0] if len(players) == 1 else {}
        self.show_signal(pick)
        if pick.get("battery") is None and batteryicon.state_of(pick)[0] != battery.PROBLEM:
            self.power_icon.hide()
            self.power_text.hide()
            return
        state, why = batteryicon.state_of(pick)
        level = pick.get("battery")
        words = {battery.CHARGING: "charging", battery.FULL: "full",
                 battery.PROBLEM: "charging problem"}.get(state, "")
        if state == battery.DRAINING and pick.get("hours_left"):
            words = battery.describe(pick["hours_left"])
        text = (f"{level}%" if level is not None else "") + (f" · {words}" if words else "")
        self.power_icon.setPixmap(batteryicon.pixmap(level, state, True, 28))
        self.power_text.setText(text)
        tip = f"Controller battery: {why}"
        if state == battery.DRAINING and pick.get("hours_left"):
            tip += f" {battery.describe(pick['hours_left']).capitalize()}, at the rate it's been draining."
        for w in (self.power_icon, self.power_text):
            w.setToolTip(tip)
            w.setVisible(True)
        if state == battery.PROBLEM:
            self.power_text.setStyleSheet(f"color: {batteryicon.RED}; font-weight: bold;")
        else:
            self.power_text.setStyleSheet("")

    @staticmethod
    def switchable(note: dict) -> list[dict]:
        """The controllers Switch off can switch off: the wireless ones."""
        return [c for c in note.get("controllers") or [] if isinstance(c, dict)
                and c.get("connection") == "wireless"]

    def switch_off(self) -> None:
        """Ask the driver to switch the wireless controllers off."""
        try:
            status.POWER_OFF_PATH.touch()
        except OSError as e:
            QMessageBox.warning(self, "Buff", f"Couldn't ask the driver: {e}")
            return
        self.off_button.setEnabled(False)
        self.off_button.setText("Put it down…")

        def ready() -> None:
            self.off_button.setEnabled(True)
            self.off_button.setText("Switch off")
        QTimer.singleShot(10000, ready)

    def show_connection(self, note: dict) -> None:
        text = "" if len(TestPage.controllers(note)) > 1 else connection_text(note)
        self.connection.setVisible(bool(text))
        if not text:
            return
        self.connection.setText(text)
        self.connection.setToolTip(
            "How the controller is connected: by its USB cable (wired) or through its "
            "wireless receiver." if " · " not in text else
            "How each controller is connected: by its USB cable (wired) or through its "
            "wireless receiver.")

    def show_signal(self, player: dict) -> None:
        from buff import batteryicon
        visible = player.get("connection") == "wireless"
        self.signal_icon.setVisible(bool(visible))
        self.signal_text.setVisible(bool(visible))
        if visible:
            sig = player.get("signal")
            self.signal_icon.setPixmap(batteryicon.signal_pixmap(sig["bars"] if sig else None, 24))
            self.signal_text.setText(sig["words"] if sig else "checking…")
            for w in (self.signal_icon, self.signal_text):
                w.setToolTip(signal_tip(player))

    def toggle_driver(self) -> None:
        from buff import programs
        if driver_active():
            if device.hide_rule_installed() and QMessageBox.question(
                    self, "Stop the driver",
                    "Stop Buff's driver? Until you start it again, " + device.stopped_effect()
                    + ".") != QMessageBox.StandardButton.Yes:
                return
            r = systemctl("stop", SERVICE)
        else:
            r = systemctl("start", SERVICE)
            if not programs.tray_running():
                programs.start_tray()
        if r.returncode:
            QMessageBox.warning(self, "Buff", r.stderr or "systemctl failed")
        self.show_driver()

    def restart_buff(self) -> None:
        from buff import programs
        self.restart_button.setEnabled(False)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            programs.restart_all()
        finally:
            QApplication.restoreOverrideCursor()
            self.restart_button.setEnabled(True)
        self.show_driver()

    def quit_buff(self) -> None:
        from buff import programs
        if QMessageBox.question(
                self, "Quit Buff",
                "Stop the driver, the tray icon and the Quick Menu Overlay? Until you start Buff "
                "again, " + device.stopped_effect() + ".") \
                != QMessageBox.StandardButton.Yes:
            return
        programs.quit_all()
        self.window().close()

    def open_tool(self, which: str) -> None:
        if self.tool is not None:
            self.tool.raise_()
            return
        self.resume_driver = driver_active()
        if self.resume_driver:
            from buff import programs
            systemctl("stop", SERVICE)
            programs.hold_driver()  # started again even if the app crashes meanwhile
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
            from buff import programs
            programs.release_driver()
            systemctl("start", SERVICE)
        self.show_driver()

    def closeEvent(self, event) -> None:
        if not self.settings.keep_or_lose():
            event.ignore()
            return
        if self.tool is not None:
            self.tool.close()
        try:
            import json
            theme.WINDOW_PATH.parent.mkdir(parents=True, exist_ok=True)
            theme.WINDOW_PATH.write_text(json.dumps({"w": self.width(), "h": self.height()}))
        except OSError:
            pass
        super().closeEvent(event)


def main() -> int:
    from buff import diagnose
    diagnose.install_crash_log()
    application = QApplication(sys.argv)
    application.setApplicationName("Buff")
    application.setDesktopFileName("buff")
    theme.start(application)
    application.setWindowIcon(QIcon(ICON))

    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    name = f"buff-app-{os.getuid()}"
    other = QLocalSocket()
    other.connectToServer(name)
    if other.waitForConnected(500):  # already open: bring that window forward instead
        other.write(b"show")
        other.waitForBytesWritten(500)
        other.disconnectFromServer()
        return 0
    server = QLocalServer()
    QLocalServer.removeServer(name)  # one left by a crash
    server.listen(name)

    w = MainWindow()
    w.restore()
    if needs_welcome():
        QTimer.singleShot(400, w.welcome)

    def show_again() -> None:
        conn = server.nextPendingConnection()
        if conn:
            conn.deleteLater()
        if w.isMinimized():
            w.showNormal()
        w.show()
        w.raise_()
        w.activateWindow()
    server.newConnection.connect(show_again)
    state = getattr(w, "reopened_state", {})
    if state.get("max"):
        w.showMaximized()
    elif state.get("minimized"):
        w.showMinimized()
    else:
        w.show()
    return application.exec()


if __name__ == "__main__":
    sys.exit(main())
