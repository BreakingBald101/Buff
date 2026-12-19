"""Opens the app's windows offscreen (run by CI with the newest PySide6).

Not a pytest file: it needs PySide6, which the main test run doesn't install.
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp()
os.environ["XDG_RUNTIME_DIR"] = tempfile.mkdtemp()
os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp()

from PySide6.QtWidgets import QApplication, QComboBox, QTabWidget  # noqa: E402

from buff import tray, ui, report, tuning  # noqa: E402
from buff.macro_dialog import MacroDialog  # noqa: E402

app = QApplication(sys.argv)
from buff import theme  # noqa: E402
theme.start(app)
w = ui.MainWindow()
w.show()
tabs = w.centralWidget().findChild(QTabWidget)
for i in range(tabs.count()):
    tabs.setCurrentIndex(i)
    app.processEvents()
d = MacroDialog("1", "A 60, wait 200, B+X 120, key:F5 50")
d.show()
app.processEvents()
assert d.text() == "A 60, wait 200, B+X 120, key:F5 50", d.text()
tray.gauge(55, False, True)
# unsaved changes: a slider moved shows Undo; Undo goes back
w.settings.deadzone.set(0.2)
assert w.settings.dirty()
w.settings.undo_changes()
assert not w.settings.dirty()
# a controller with only the main buttons and rumble: the rest hides or greys out, and
# comes back for one that has it all
BARE = {"buttons": ["A", "B", "X", "Y", "LB", "RB", "VIEW", "MENU", "LS", "RS", "HOME", "DUP",
                    "DDOWN", "DLEFT", "DRIGHT"], "features": ["rumble"]}
for found in (BARE, None, BARE, {"buttons": BARE["buttons"] + ["PADDLE_L1"], "features": ["rumble", "lights"]}):
    w.adapt(found)
    app.processEvents()
    s = w.settings
    assert s.light_group.isEnabled() == (found is None or "lights" in found["features"])
    assert s.rumble_box.isEnabled()
    assert s.extra_rows["G1"][1].isHidden() != (found is None)
    assert s.extra_rows["PADDLE_L1"][1].isHidden() != (found is None or "PADDLE_L1" in found["buttons"])
    assert s.no_extras.isHidden() != (found is BARE)
    assert all(not b.isEnabled() for b in s.audio_boxes[:3]) == (found is not None)
    assert all(b.isEnabled() for b in s.audio_boxes[3:])  # equalizer, surround: any output
# A raw off-center reading is still visible when the profile filters it out.
real_settings = w.test.settings_in_use
w.test.settings_in_use = lambda: tuning.Config(deadzone=.08)
w.test.show_state(report.State(lx=1638, rt=1023))
w.test.update_readings()
assert w.test.values[1, "LS"].text() == "5.0%"
assert w.test.values[2, "LS"].text() == "0.0%"
assert w.test.values[2, "RT"].text() == "100.0%"
w.test.preview.setChecked(False)
assert w.test.values[2, "RT"].isHidden() and w.test.view.out_sticks is None
w.test.preview.setChecked(True)
assert w.test.view.out_sticks["LS"] == (0, 0)
w.test.settings_in_use = real_settings
w.test.clear_readings()
assert w.test.values[1, "LS"].text() == "—"
w.adapt(None)
assert w.settings.main_labels["A"].text() == "A"
# settings per controller: one connected, given its own profile
from buff import caps, status  # noqa: E402
real = getattr(status, "read")
status.read = lambda: {"controllers": [{"name": "SCUF Envision Pro V2", "ids": "1b1c:3a08",
                                        "connection": "wireless"}]}
w.advanced.show_pins()
app.processEvents()
picks = [c for c in w.advanced.pins_inner.findChildren(QComboBox)]
assert len(picks) == 1 and picks[0].itemText(0) == "Follow the game"
# two SCUFs on: the Test tab offers both, and players can swap
CAN = {**BARE, "buttons": BARE["buttons"] + ["PADDLE_L1"]}
status.read = lambda: {"connected": True, "controllers": [
    {"player": 1, "binding": "first", "name": "SCUF Envision Pro V2", "ids": "1b1c:3a08", "connection": "wireless", "can": CAN},
    {"player": 2, "binding": "second", "name": "SCUF Envision Pro V2 (cable)", "ids": "1b1c:3a05", "connection": "wired", "can": CAN}]}
w.test.connect()
assert not w.test.pick_row.isHidden() and w.test.pick.count() == 2
w.test.pick.setCurrentIndex(1)
assert w.test.assign.isEnabled()
w.test.assignment_choices()
choices = w.test.assign_menu.actions()
assert len(choices) == 4 and not choices[1].isEnabled()
assert choices[0].text().startswith("Swap with Player 1")
choices[0].trigger()
assert status.take_assignment(2) == [1, "second", "first"]
# the stick check reads the player picked, not whichever controller comes first
pipe = os.path.join(tempfile.mkdtemp(), "pad")
os.mkfifo(pipe)
asked = []
real_node_of, real_decoder_for = ui.device.node_of, ui.device.decoder_for
ui.device.node_of = lambda c: asked.append(c["player"]) or pipe
ui.device.decoder_for = lambda node: type("D", (), {"parse": lambda self, d: report.State(lx=1638)})()
w.test.check_sticks.click()
drift = w.advanced.drift
assert tabs.currentWidget() == w.advanced.tools and asked[-1] == 2
writer = os.open(pipe, os.O_WRONLY)
drift.began -= drift.WAIT + .1
for _ in range(25):
    os.write(writer, b"x")
    drift.tick()
assert .049 < drift.worst["Left"] < .051 and drift.worst["Right"] == 0
drift.report()
assert drift.suggested == .06 and drift.fd is None and "Player 2" in drift.text.text()
os.close(writer)
ui.device.node_of, ui.device.decoder_for = real_node_of, real_decoder_for
tabs.setCurrentIndex(0)
w.test.pick.setCurrentIndex(0)
status.read = lambda: {"connected": True, "controllers": [
    {"player": 2, "name": "SCUF Envision Pro V2 (cable)", "ids": "1b1c:3a05", "connection": "wired", "can": CAN}]}
w.test.connect()
assert not w.test.pick_row.isHidden() and w.test.pick.isEnabled()  # it opens…
labels = [w.test.pick.itemText(i) for i in range(w.test.pick.count())]
assert labels == ["Player 2: SCUF Envision Pro V2 (cable)", "SCUF Envision Pro V2: off"], labels
assert not w.test.pick.model().item(1).isEnabled()  # …and the SCUF that's off is there, greyed
status.read = lambda: {"controllers": []}
w.test.connect()
assert not w.test.pick_row.isHidden() and w.test.pick.currentIndex() == -1  # all off: listed
caps.forget_seen("1b1c:3a08")
caps.forget_seen("1b1c:3a05")
w.test.connect()
assert w.test.pick_row.isHidden()  # forgotten: nothing left to list
status.read = real
w.adapt(None)
# every look builds and applies
for look in (theme.Appearance(theme="light", shell="white", size="larger"),
             theme.Appearance(theme="dark", accent="#ffb300", shell="red")):
    theme.use(look)
    theme.apply(app)
    w.test.view.grab()
    app.processEvents()
# the overlay passes over odd messages and keeps working
from buff import overlay  # noqa: E402
o = overlay.Overlay()
for data in (b"[1]", b"null", b"{", b"\xff", b"[" * 5000, b'{"menu": "open"}',
             b'{"menu": "preview", "look": {"size": 5, "position": [], "accent": "#zz"}}',
             b'{"osd": "volume", "value": 100000000000000000000000}',
             b'{"osd": "text", "text": 7}', b'{"history": "input", "new": 5, "held": null}',
             b'{"menu": "nav", "button": {"x": 1}}', b'{"menu": "close"}'):
    o.take(data)
    app.processEvents()
o.handle({"player": 3, "history": "on", "shortcut": "Home + LS"})
app.processEvents()
assert o.windows[3][1].isVisible() and o.windows[3][1].live
o.handle({"player": 3, "history": "off"})
assert not o.windows[3][1].isVisible()
o.close()
print(f"app OK: {tabs.count()} tabs, macro editor, tray icon, themes, unsaved changes, overlay")
