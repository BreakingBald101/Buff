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

from PySide6.QtWidgets import QApplication, QTabWidget  # noqa: E402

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
    assert all(not b.isEnabled() for b in s.audio_boxes) == (found is not None)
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
