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

from PySide6.QtWidgets import QApplication, QComboBox, QPushButton, QTabWidget  # noqa: E402

from buff import tray, ui  # noqa: E402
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
# a PlayStation pad: its own names on the Main buttons page and the Test picture, and only
# the buttons it has drawn
w.adapt({**BARE, "family": "playstation"})
assert w.settings.main_labels["A"].text() == "Cross (✕)"
assert w.test.view.labels["A"] == "✕" and "G1" not in w.test.view.only
assert w.test.view.family == "playstation"  # its own outline, switched automatically
w.test.view.grab()
w.adapt(None)
assert w.settings.main_labels["A"].text() == "A" and w.test.view.only is None
assert w.test.view.family in (None, "scuf")  # back to the SCUF outline
# a gamepad Buff hasn't been told about: the offer bar, and choosing leaves it
from buff import caps, generic, status
note = {"unrecognised": [{"name": "Xbox controller", "ids": "045e:0b12", "how": "ask"}]}
w.show_offer(note)
assert not w.offer.isHidden()
generic.choose(0x045E, 0x0B12, False)
w.offered = None
w.show_offer({"unrecognised": [{"name": "Xbox controller", "ids": "045e:0b12", "how": "left"}]})
assert w.offer.isHidden()
# settings per controller: one connected, given its own profile
real = getattr(status, "read")
status.read = lambda: {"controllers": [{"name": "SCUF Envision Pro V2", "ids": "1b1c:3a08",
                                        "connection": "wireless"}]}
w.advanced.show_others()
app.processEvents()
forget = [b for b in w.advanced.others_inner.findChildren(QPushButton) if b.text() == "Forget"]
assert forget, "a Forget button for each controller on the list"
forget[0].click()
app.processEvents()
assert "045e:0b12" not in generic.choices()
picks = [c for c in w.advanced.others_inner.findChildren(QComboBox)]
assert len(picks) == 1 and picks[0].itemText(0) == "Follow the game"
# two controllers on: the Test tab offers both and draws the chosen one as itself
XBOX_CAN = {**BARE, "buttons": BARE["buttons"] + ["SHARE"], "family": "xbox"}
SCUF_CAN = {**BARE, "family": "scuf"}
status.read = lambda: {"connected": True, "controllers": [
    {"player": 1, "name": "SCUF Envision Pro V2", "ids": "1b1c:3a08", "connection": "wireless", "can": SCUF_CAN},
    {"player": 2, "name": "Xbox controller", "ids": "045e:0b13", "connection": "wireless", "can": XBOX_CAN}]}
w.test.connect()
assert not w.test.pick_row.isHidden() and w.test.pick.count() == 2
assert w.test.view.family in (None, "scuf")  # player 1 first
w.test.pick.setCurrentIndex(1)
assert w.test.view.family == "xbox" and "SHARE" in w.test.view.only
assert w.appearance.preview.family == "xbox"  # the Appearance tab's picture follows
assert w.test.live is not None and w.test.live.player == 2  # only the Xbox pad's presses
w.test.pick.setCurrentIndex(0)
assert w.test.view.family in (None, "scuf") and w.test.view.only is None
status.read = lambda: {"connected": True, "controllers": [
    {"player": 2, "name": "Xbox controller", "ids": "045e:0b13", "connection": "wireless", "can": XBOX_CAN}]}
w.test.connect()
assert not w.test.pick_row.isHidden() and w.test.pick.isEnabled()  # it opens…
labels = [w.test.pick.itemText(i) for i in range(w.test.pick.count())]
assert labels == ["Player 2: Xbox controller", "SCUF Envision Pro V2: off"], labels
assert not w.test.pick.model().item(1).isEnabled()  # …and the SCUF that's off is there, greyed
assert w.test.view.family == "xbox"
status.read = lambda: {"controllers": []}
w.test.connect()
assert not w.test.pick_row.isHidden() and w.test.pick.currentIndex() == -1  # all off: listed
caps.forget_seen("1b1c:3a08")
caps.forget_seen("045e:0b13")
w.test.connect()
assert w.test.pick_row.isHidden()  # forgotten: nothing left to list
w.test.live_stop()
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
o.close()
print(f"app OK: {tabs.count()} tabs, macro editor, tray icon, themes, unsaved changes, overlay")
