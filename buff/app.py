"""The setup app: map every control on a picture of the controller, then test it live.

Run with:  python3 -m buff.app
It only reads the controller. The one thing it writes is the map file.
"""

from __future__ import annotations

import os
import sys

from PySide6.QtCore import QSocketNotifier, Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from buff import device, discover, mapping
from buff.discover import DSTEPS, Recorder
from buff.mapping import STEPS, InputState, Reader, Session
from buff.view import ControllerView
from buff import theme
from buff.theme import T



NAMES = {
    "LB": "the left bumper", "RB": "the right bumper", "LT": "the left trigger",
    "RT": "the right trigger", "VIEW": "View", "MENU": "Menu", "HOME": "the SCUF button",
    "LS": "the left stick click", "RS": "the right stick click", "DUP": "d-pad up",
    "DDOWN": "d-pad down", "DLEFT": "d-pad left", "DRIGHT": "d-pad right",
    "LX-": "left stick left", "LX+": "left stick right", "LY-": "left stick up",
    "LY+": "left stick down", "RX-": "right stick left", "RX+": "right stick right",
    "RY-": "right stick up", "RY+": "right stick down",
}

KIND_HINT = {
    "button": "That moved a stick or trigger. This step wants a button.",
    "trigger": "That was a button. Pull the highlighted trigger.",
    "stick": "That was a button. Push the highlighted stick.",
}


class Window(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Buff: SCUF Envision setup")
        self.resize(1040, 860)
        self.dev = None
        self.notifier: QSocketNotifier | None = None
        self.state: InputState | None = None
        self.ranges: dict[int, tuple[int, int]] = {}
        self.session = Session()
        self.reader: Reader | None = None
        self.mode = "mapping"  # mapping | letgo | test | discover
        self.after_letgo = None
        self.rec: Recorder | None = None
        self.dindex = 0
        self.raw: dict[int, tuple[str, QSocketNotifier]] = {}
        self.names: dict[int, str] = {}  # key code -> control name, from the saved map

        self.view = ControllerView()
        self.status = QLabel()
        self.prompt = QLabel()
        self.prompt.setAlignment(Qt.AlignmentFlag.AlignCenter)
        f = QFont()
        f.setPointSize(20)
        f.setBold(True)
        self.prompt.setFont(f)
        self.detail = QLabel()
        self.detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.detail.setWordWrap(True)
        self.detail.setMinimumHeight(26)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setMaximum(len(STEPS) + 1)

        self.b_back = QPushButton("← Back")
        self.b_skip = QPushButton("Skip")
        self.b_restart = QPushButton("Start over")
        self.b_main = QPushButton()
        self.b_main.setObjectName("primary")
        self.b_back.clicked.connect(self.on_back)
        self.b_skip.clicked.connect(self.on_skip)
        self.b_restart.clicked.connect(self.on_restart)
        self.b_main.clicked.connect(self.on_main)
        self.b_find = QPushButton("Find hidden buttons")
        self.b_find.clicked.connect(self.start_discover)

        buttons = QHBoxLayout()
        for b in (self.b_back, self.b_skip, self.b_restart):
            buttons.addWidget(b)
        buttons.addStretch(1)
        buttons.addWidget(self.b_find)
        buttons.addWidget(self.b_main)

        col = QVBoxLayout()
        col.addWidget(self.status)
        col.addWidget(self.view, 1)
        col.addWidget(self.prompt)
        col.addWidget(self.detail)
        col.addWidget(self.progress)
        col.addLayout(buttons)
        root = QWidget()
        root.setLayout(col)
        self.setCentralWidget(root)

        self.poll = QTimer(self)
        self.poll.timeout.connect(self.tick)
        self.poll.start(100)

        saved = mapping.load()
        if saved and saved.get("controls"):
            self.enter_test(saved, fresh=False)
        self.connect_device()
        self.refresh()

    # -- device --------------------------------------------------------------

    def connect_device(self) -> None:
        dev = device.find_gamepad() or other_gamepad()
        if dev is None:
            return
        self.dev = dev
        from buff import caps, view
        family = caps.FAMILIES.get(dev.info.vendor, "other")
        self.view.family = family if family in view.SHAPES else None  # its own outline
        self.view.labels = view.FAMILY_GLYPHS.get(family, {})
        self.ranges = device.axis_ranges(dev)
        self.state = InputState(self.ranges)
        self.notifier = QSocketNotifier(dev.fd, QSocketNotifier.Type.Read, self)
        self.notifier.activated.connect(self.on_readable)
        if self.mode == "discover":
            self.open_raw()

    def drop_device(self) -> None:
        if self.notifier:
            self.notifier.setEnabled(False)
            self.notifier.deleteLater()
        if self.dev:
            try:
                self.dev.close()
            except OSError:
                pass
        self.dev = self.notifier = self.state = None
        self.view.pressed.clear()
        self.close_raw()

    # -- raw channels (only while finding hidden buttons) ---------------------

    def open_raw(self) -> list[str]:
        failed = []
        for path, iface in discover.raw_nodes().items():
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                failed.append(path)
                continue
            n = QSocketNotifier(fd, QSocketNotifier.Type.Read, self)
            n.activated.connect(lambda *_args, fd=fd: self.on_raw(fd))
            self.raw[fd] = (iface, n)
        return failed

    def close_raw(self) -> None:
        for fd, (_iface, n) in self.raw.items():
            n.setEnabled(False)
            n.deleteLater()
            try:
                os.close(fd)
            except OSError:
                pass
        self.raw.clear()

    def on_raw(self, fd: int) -> None:
        iface = self.raw.get(fd, ("", None))[0]
        while True:
            try:
                data = os.read(fd, 256)
            except BlockingIOError:
                break
            except OSError:
                self.raw.pop(fd, None)
                break
            if not data:
                break
            if self.rec:
                self.rec.raw(iface, data)
        self.refresh_discover_detail()

    def on_readable(self) -> None:
        try:
            for ev in self.dev.read():
                self.on_event(ev.type, ev.code, ev.value)
        except BlockingIOError:
            pass
        except OSError:  # controller switched off or receiver unplugged
            self.drop_device()
        self.refresh()

    def tick(self) -> None:
        if self.dev is None:
            self.connect_device()
            self.refresh()
        elif self.mode == "letgo" and self.state.released():
            self.finish_letgo()

    # -- input ---------------------------------------------------------------

    def on_event(self, etype: int, code: int, value: int) -> None:
        hit = self.state.feed(etype, code, value)
        if self.mode == "discover":
            if etype == 1 and self.rec:
                self.rec.key(code, value)
            self.view.pressed = self.reader.pressed(self.state) if self.reader else set()
            self.refresh_discover_detail()
            return
        if self.mode == "test":
            self.show_live()
            return
        if self.mode == "letgo":
            if self.state.released():
                self.finish_letgo()
            return
        if hit is None:
            return
        result, detail = self.session.offer(hit)
        if result == "ok":
            label = detail
            self.view.done.add(label)
            self.view.flash = label
            if label.startswith("P"):
                self.view.extras.append(label)
            self.say("Got it ✓", T.good)
            self.wait_letgo()
        elif result == "taken":
            self.say(f"That one is already recorded as {self.name(detail)}. "
                     "Let go, then press the highlighted one.", T.warn)
            self.wait_letgo(advance=False)
        elif result == "wrong":
            self.say(KIND_HINT[detail], T.warn)
            self.wait_letgo(advance=False)

    def wait_letgo(self, advance: bool = True) -> None:
        self.mode = "letgo"
        self.after_letgo = advance
        if self.state.released():
            QTimer.singleShot(350, self.finish_letgo)

    def finish_letgo(self) -> None:
        if self.mode != "letgo" or not self.state or not self.state.released():
            return
        self.mode = "mapping"
        self.view.flash = None
        if self.after_letgo:
            self.say("")
        self.refresh()

    # -- buttons -------------------------------------------------------------

    def on_back(self) -> None:
        if self.mode == "test":
            return
        if self.mode == "discover":
            self.dindex = max(0, self.dindex - 1)
            self.rec.begin(DSTEPS[self.dindex].id)
            self.refresh()
            return
        s = self.session
        if s.in_extras and s.extras:
            label = f"P{len(s.extras)}"
            self.view.extras.remove(label)
            self.view.done.discard(label)
        elif s.index > 0:
            self.view.done.discard(STEPS[s.index - 1].id)
        s.back()
        self.mode = "mapping"
        self.say("")
        self.refresh()

    def on_skip(self) -> None:
        if self.mode == "discover":
            self.rec.heard.pop(DSTEPS[self.dindex].id, None)
            self.next_discover()
            return
        self.session.skip()
        self.mode = "mapping"
        self.say("Skipped.", T.muted)
        self.refresh()

    def on_restart(self) -> None:
        if self.mode == "discover":
            self.close_raw()
            self.view.back = False
            self.mode = "test"
            self.say("Stopped. Nothing was saved.", T.muted)
            self.refresh()
            return
        self.session = Session()
        self.view.done.clear()
        self.view.extras.clear()
        self.view.sticks.clear()
        self.view.triggers = {"LT": 0.0, "RT": 0.0}
        self.mode = "mapping"
        self.say("")
        self.refresh()

    def on_main(self) -> None:
        if self.mode == "discover":
            self.next_discover()
        elif self.mode == "test":
            self.on_restart()
        elif self.session.in_extras:
            self.finish()

    def finish(self) -> None:
        info = {"name": self.dev.name if self.dev else "",
                "vendor": f"{self.dev.info.vendor:04x}" if self.dev else "",
                "product": f"{self.dev.info.product:04x}" if self.dev else ""}
        data = mapping.to_map(self.session, info, self.ranges)
        path = mapping.save(data)
        self.enter_test(data, fresh=True)
        if not self.dev:
            self.say(f"Saved to {path}", T.good)
            return
        from buff import generic, layout
        ids = (self.dev.info.vendor, self.dev.info.product)
        complete = (layout.from_map(data) is not None if ids[0] in device.VENDORS
                    else generic.taught_ok(data))  # (another make is read by generic)
        if ids in device.MODELS and device.MODELS[ids].layout:
            self.say(f"Saved to {path}. Buff already knows this model, so this is a check: "
                     "nothing about the driver changes.", T.good)
        elif not complete:
            self.say("Saved, but the layout is missing something Buff needs (all four stick "
                     "directions, both triggers and the main buttons). Run it again.", T.bad)
        else:
            mapping.save(data, layout.learned_path(*ids))
            if ids[0] not in device.VENDORS:  # another make: taught means "use it"
                generic.choose(*ids, True)
            self.say("Learned. Buff now drives this controller: it takes over within a "
                     "second once the driver runs again.", T.good)

    # -- finding hidden buttons ---------------------------------------------

    def start_discover(self) -> None:
        if self.dev is None:
            self.say("Switch the controller on first.", T.warn)
            return
        failed = self.open_raw()
        if not self.raw:
            self.say("Can't read the controller's private channel yet: the permission rule "
                     "isn't active for it.", T.bad)
            return
        self.rec = Recorder()
        self.dindex = 0
        self.rec.begin(DSTEPS[0].id)
        self.mode = "discover"
        self.say("Could not open: " + ", ".join(failed) if failed else "", T.warn)
        self.refresh()

    def next_discover(self) -> None:
        step = DSTEPS[self.dindex]
        if step.control and self.rec.heard.get(step.id, {}).get("keys"):
            self.view.done.add(step.control)
        self.dindex += 1
        if self.dindex < len(DSTEPS):
            self.rec.begin(DSTEPS[self.dindex].id)
            self.say("")
            self.refresh()
            return
        path = self.rec.save()
        self.close_raw()
        self.view.back = False
        self.view.target = None
        self.mode = "test"
        self.say(f"Recorded. Thank you! Saved to {path}", T.good)
        self.refresh()

    def refresh_discover_detail(self) -> None:
        if self.mode != "discover" or not self.rec:
            return
        step = DSTEPS[self.dindex]
        heard = self.rec.heard.get(step.id, {"keys": [], "private": 0})
        bits = []
        if heard["keys"]:
            names = sorted({self.names.get(k, f"code {k}") for k in heard["keys"]})
            bits.append(f"{len(heard['keys'])} press(es), acting as {', '.join(names)}")
        if heard["private"]:
            bits.append(f"{heard['private']} private message(s)")
        live = any("data" in r for r in self.rec.rows)
        bits.append("private channel: listening ✓" if live else "private channel: not heard yet")
        if step.id == "REST":
            text = ("Listening… " + (" · ".join(bits) if bits else "quiet so far")
                    + ". Press Next after a few seconds.")
        else:
            text = ("Heard: " + " · ".join(bits)) if bits else "Nothing heard yet."
        self.say(text, T.good if bits and step.id != "REST" else T.muted)

    def enter_test(self, data: dict, fresh: bool) -> None:
        self.reader = Reader(data)
        self.names = {e["code"]: NAMES.get(c, c) for c, e in data.get("controls", {}).items()
                      if e["type"] == "key"}
        self.mode = "test"
        controls = data.get("controls", {})
        self.view.done = set(controls)
        self.view.extras = sorted((c for c in controls if c.startswith("P")),
                                  key=lambda c: int(c[1:]))
        if not fresh:
            self.say("Using your saved map. Press anything to see it light up.", T.muted)
        self.refresh()

    def show_live(self) -> None:
        if not self.reader or not self.state:
            return
        self.view.pressed = self.reader.pressed(self.state)
        for t in ("LT", "RT"):
            self.view.triggers[t] = self.reader.trigger(self.state, t)
        for side in ("L", "R"):
            self.view.sticks[side + "S"] = self.reader.stick(self.state, side)

    # -- display -------------------------------------------------------------

    @staticmethod
    def name(cid: str) -> str:
        if cid.startswith("P"):
            return f"paddle {cid[1:]}"
        return NAMES.get(cid, cid)

    def say(self, text: str, colour: str | None = None) -> None:
        self.detail.setText(text)
        self.detail.setStyleSheet(f"color: {colour or T.text}; font-size: {round(14 * T.scale)}px;")

    def refresh(self) -> None:
        on = self.dev is not None
        self.status.setText(
            f"{theme.dot(T.good)} Controller connected" if on else
            f"{theme.dot(T.good)} Buff already knows this controller's layout and keeps its "
            "built-in gamepad private, so Steam and games can't mix it up. There's nothing "
            "to check here." if device.private_gamepad() else
            f"{theme.dot(T.bad)} Controller not found: switch it on "
            "(wireless or cable). This page will notice by itself.")
        s = self.session
        v = self.view
        testing = self.mode == "test"
        v.target, v.arrow, v.extras_target = None, "", False
        self.b_find.setVisible(testing and on)
        if self.mode == "discover":
            step = DSTEPS[self.dindex]
            v.back = step.control not in ("", "A")
            v.target = step.control or None
            self.prompt.setText(step.prompt)
            self.progress.setVisible(True)
            self.progress.setMaximum(len(DSTEPS))
            self.progress.setValue(self.dindex)
            for b, text, show in ((self.b_back, "← Back", self.dindex > 0),
                                  (self.b_skip, "I don't have this one", step.id != "REST"),
                                  (self.b_restart, "Cancel", True)):
                b.setText(text)
                b.setVisible(show)
                b.setEnabled(True)
            self.b_main.setText("Done ✓" if self.dindex == len(DSTEPS) - 1 else "Next →")
            self.b_main.setVisible(True)
            return
        self.progress.setMaximum(len(STEPS) + 1)
        self.b_skip.setText("Skip")
        self.b_restart.setText("Start over")
        self.b_back.setVisible(not testing)
        self.b_skip.setVisible(not testing and not s.in_extras)
        self.b_restart.setVisible(not testing)
        self.progress.setVisible(not testing)
        if testing:
            self.prompt.setText("All set. Try anything: it lights up on the picture.")
            self.b_main.setText("Map again")
            self.b_main.setVisible(True)
            return
        self.progress.setValue(s.index + (1 if s.in_extras else 0))
        self.b_back.setEnabled(s.index > 0 or bool(s.extras))
        if s.in_extras:
            v.extras_target = True
            self.prompt.setText("Now each back paddle and side button, one at a time")
            self.b_main.setText("I've done them all  ✓")
            self.b_main.setVisible(True)
            return
        step = s.step
        self.b_main.setVisible(False)
        if step:
            v.target, v.arrow = step.control, step.arrow
            self.prompt.setText(step.prompt)
        if self.mode == "letgo" and not self.detail.text():
            self.say("Let go…", T.muted)


def other_gamepad():
    """A gamepad of another make (Xbox, PlayStation…), when no SCUF is on."""
    import evdev
    from buff import generic
    for m in generic.find():
        try:
            return evdev.InputDevice(m.node)
        except OSError:
            continue
    return None


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Buff: SCUF Envision setup")
    theme.start(app)
    w = Window()
    w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
