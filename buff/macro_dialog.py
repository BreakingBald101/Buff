"""The macro editor: steps you can see and change, or a recording from the controller."""

from __future__ import annotations

import os
import time

from PySide6.QtCore import QSocketNotifier, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from buff import device, macros, tuning

NOTHING = "—"
CHOOSE_KEY = "__key__"
QUIET_STOP = 3.0  # a recording stops itself after this long with nothing pressed


class StepRow(QWidget):
    """One step: up to two buttons held for a time, or a pause."""

    def __init__(self, dialog: MacroDialog, names: frozenset[str], ms: int) -> None:
        super().__init__()
        self.dialog = dialog
        self.wait = not names
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.number = QLabel()
        self.number.setFixedWidth(26)
        row.addWidget(self.number)
        self.combos: list[QComboBox] = []
        if self.wait:
            row.addWidget(QLabel("Wait"))
        else:
            row.addWidget(QLabel("Press"))
            picked = macros._sorted(names) + [None]
            for i in range(2):
                combo = self._combo(optional=i > 0, value=picked[i] if i < len(picked) else None)
                self.combos.append(combo)
                if i:
                    row.addWidget(QLabel("and"))
                row.addWidget(combo, 1)
            row.addWidget(QLabel("for"))
        self.ms = QSpinBox()
        self.ms.setRange(macros.SHORTEST, macros.LONGEST)
        self.ms.setSingleStep(10)
        self.ms.setSuffix(" ms")
        self.ms.setValue(ms)
        self.ms.valueChanged.connect(lambda _v: dialog.changed())
        row.addWidget(self.ms)
        if self.wait:
            row.addStretch(1)
        for text, tip, slot in (("↑", "Move up", lambda: dialog.move(self, -1)),
                                ("↓", "Move down", lambda: dialog.move(self, 1)),
                                ("✕", "Remove this step", lambda: dialog.remove(self))):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.setFixedSize(36, 30)
            b.setStyleSheet("padding: 0; font-size: 15px;")
            b.clicked.connect(slot)
            row.addWidget(b)

    def _combo(self, optional: bool, value: str | None) -> QComboBox:
        combo = QComboBox()
        if optional:
            combo.addItem(NOTHING, None)
        for target, label in macros.NAMES.items():
            combo.addItem(label[0].upper() + label[1:], target)
        combo.addItem("Keyboard key…", CHOOSE_KEY)
        if value and value.startswith(tuning.KEY_PREFIX):
            combo.insertItem(combo.count() - 1, f"{macros.name(value)}", value)
        combo.setCurrentIndex(max(0, combo.findData(value)))
        combo.currentIndexChanged.connect(lambda _i, c=combo: self._picked(c))
        return combo

    def _picked(self, combo: QComboBox) -> None:
        if combo.currentData() == CHOOSE_KEY:
            from buff.ui import KeyDialog
            ask = KeyDialog("this step", self)
            if ask.exec() and ask.target:
                i = combo.findData(ask.target)
                if i < 0:
                    combo.insertItem(combo.count() - 1, macros.name(ask.target), ask.target)
                    i = combo.findData(ask.target)
                combo.setCurrentIndex(i)
            else:
                combo.setCurrentIndex(0)
        self.dialog.changed()

    def step(self) -> macros.Step:
        names = frozenset(c.currentData() for c in self.combos
                          if c.currentData() not in (None, CHOOSE_KEY))
        if not self.wait and not names:
            names = frozenset({"A"})
        return names, self.ms.value()


class MacroDialog(QDialog):
    def __init__(self, number: str, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Macro {number}")
        self.resize(720, 520)
        intro = QLabel(
            f"A macro presses buttons for you, one step after another. Set an extra button "
            f"(a paddle, say) to <b>Macro {number}</b> in Settings, and each press of it plays "
            f"these steps once.<br>Build the steps below, or press <b>Record</b> and do it on "
            f"the controller.")
        intro.setWordWrap(True)
        self.rows: list[StepRow] = []
        self.list = QVBoxLayout()
        self.list.setSpacing(6)
        holder = QWidget()
        outer = QVBoxLayout(holder)
        outer.addLayout(self.list)
        self.empty = QLabel("No steps yet.")
        self.empty.setProperty("role", "muted")
        outer.addWidget(self.empty)
        outer.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(holder)

        add_press = QPushButton("+ Press a button")
        add_press.clicked.connect(lambda: self.add(frozenset({"A"}), 60))
        add_wait = QPushButton("+ Pause")
        add_wait.clicked.connect(lambda: self.add(frozenset(), 200))
        self.record_button = QPushButton("● Record from the controller")
        self.record_button.clicked.connect(self.toggle_record)
        clear = QPushButton("Clear")
        clear.clicked.connect(self.clear)
        tools = QHBoxLayout()
        for b in (add_press, add_wait, self.record_button):
            tools.addWidget(b)
        tools.addStretch(1)
        tools.addWidget(clear)

        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setProperty("role", "accent")
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setProperty("role", "muted")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        col = QVBoxLayout(self)
        col.addWidget(intro)
        col.addLayout(tools)
        col.addWidget(scroll, 1)
        col.addWidget(self.summary)
        col.addWidget(self.note)
        col.addWidget(buttons)

        self.pads: dict[int, tuple] = {}  # each controller's open node -> (decoder, notifier)
        self.source: int | None = None  # the one being recorded, once it's known
        self.frames: list[tuple[float, frozenset[str]]] = []
        self.last_held: frozenset[str] = frozenset()
        self.last_change = 0.0
        self.watch = QTimer(self)
        self.watch.timeout.connect(self.check_quiet)
        for names, ms in tuning.parse_macro(text) or []:
            self.add(names, ms, quiet=True)
        self.changed()

    # ---- the steps -------------------------------------------------------------------
    def add(self, names: frozenset[str], ms: int, quiet: bool = False) -> None:
        if len(self.rows) >= macros.MAX_STEPS:
            self.note.setText(f"A macro can have up to {macros.MAX_STEPS} steps.")
            return
        row = StepRow(self, names, ms)
        self.rows.append(row)
        self.list.addWidget(row)
        if not quiet:
            self.changed()

    def remove(self, row: StepRow) -> None:
        self.rows.remove(row)
        row.setParent(None)
        row.deleteLater()
        self.changed()

    def move(self, row: StepRow, by: int) -> None:
        i = self.rows.index(row)
        j = i + by
        if not 0 <= j < len(self.rows):
            return
        self.rows[i], self.rows[j] = self.rows[j], self.rows[i]
        self.list.removeWidget(row)
        self.list.insertWidget(j, row)
        self.changed()

    def clear(self) -> None:
        for row in list(self.rows):
            self.rows.remove(row)
            row.setParent(None)
            row.deleteLater()
        self.changed()

    def changed(self) -> None:
        for i, row in enumerate(self.rows, 1):
            row.number.setText(f"{i}.")
        self.empty.setVisible(not self.rows)
        self.summary.setText("Plays: " + macros.describe(self.text()))

    def text(self) -> str:
        return macros.to_text([row.step() for row in self.rows])

    # ---- recording ------------------------------------------------------------------
    def recording(self) -> bool:
        return bool(self.pads)

    def toggle_record(self) -> None:
        if not self.recording():
            self.start_record()
        else:
            self.stop_record()

    def start_record(self) -> None:
        """Listen to every controller that's on; the first one pressed is the one recorded."""
        nodes, problem = device.gamepad_hidraws(), ""
        for node in nodes:
            try:
                fd = os.open(node, os.O_RDONLY | os.O_NONBLOCK)
            except OSError as e:
                problem = e.strerror
                continue
            notifier = QSocketNotifier(fd, QSocketNotifier.Type.Read, self)
            notifier.activated.connect(lambda *_, fd=fd: self.read(fd))
            self.pads[fd] = (device.decoder_for(node), notifier)
        if not self.pads:
            self.note.setText(f"Can't read the controller ({problem})." if problem else
                              "The controller is off or asleep: switch it on, then Record.")
            return
        self.source = next(iter(self.pads)) if len(self.pads) == 1 else None
        self.frames, self.last_held, self.last_change = [], frozenset(), time.monotonic()
        self.watch.start(100)
        self.record_button.setText("■ Stop recording")
        self.note.setText("Recording: press the buttons on the controller, with the timing "
                          "you want. It stops by itself 3 seconds after your last press. "
                          "(Sticks and the extra buttons aren't recorded.)")

    def read(self, fd: int) -> None:
        while fd in self.pads:
            try:
                chunk = os.read(fd, 64)
            except BlockingIOError:
                break
            except OSError:  # switched off: no loss unless it's the one being recorded
                self.let_go(fd)
                if not self.pads or self.source == fd:
                    self.stop_record()
                return
            if not chunk:
                break
            st = self.pads[fd][0].parse(chunk)
            if st is None:
                continue
            if self.source is None and self.held(st):
                self.source = fd
            if fd == self.source:
                self.take(st)

    def let_go(self, fd: int) -> None:
        _decoder, notifier = self.pads.pop(fd)
        notifier.setEnabled(False)
        notifier.deleteLater()
        os.close(fd)

    @staticmethod
    def held(st) -> frozenset[str]:
        held = set(st.pressed)
        if st.lt > 512:
            held.add("LT")
        if st.rt > 512:
            held.add("RT")
        return frozenset(n for n in held if n in macros.RECORDABLE)

    def take(self, st) -> None:
        held = self.held(st)
        if held != self.last_held:
            now = time.monotonic()
            self.frames.append((now, held))
            self.last_held, self.last_change = held, now

    def check_quiet(self) -> None:
        started = any(h for _t, h in self.frames)
        if started and not self.last_held and time.monotonic() - self.last_change > QUIET_STOP:
            self.stop_record()

    def stop_record(self) -> None:
        self.watch.stop()
        for fd in list(self.pads):
            self.let_go(fd)
        self.record_button.setText("● Record from the controller")
        steps = macros.from_recording(self.frames, time.monotonic())
        if not steps:
            self.note.setText("Nothing was pressed, so nothing was recorded.")
            return
        self.clear()
        for names, ms in steps:
            self.add(names, ms, quiet=True)
        self.changed()
        self.note.setText(f"Recorded {len(steps)} steps. Change any of them below, or "
                          f"record again.")

    def done(self, result: int) -> None:  # closing by any route stops a recording
        if self.recording():
            self.stop_record()
        super().done(result)
