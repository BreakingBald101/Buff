"""The README's screenshots (docs/test.png, docs/settings.png, docs/quick-menu.png), made afresh offscreen
with example settings and a pretend controller: nothing real is read or changed.

    python3 docs/make-screenshots.py          (needs PySide6)

Run it before a release whose app looks different."""
import os
import sys
import tempfile

here = os.path.dirname(os.path.abspath(__file__))
repo = os.path.dirname(here)
out = sys.argv[1] if len(sys.argv) > 1 else here
sys.path.insert(0, repo)
for var in ("XDG_CONFIG_HOME", "XDG_RUNTIME_DIR", "XDG_STATE_HOME", "XDG_CACHE_HOME",
            "XDG_DATA_HOME"):
    os.environ[var] = tempfile.mkdtemp()
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["BUFF_NO_UPDATE_CHECK"] = "1"  # no network

from buff import tuning, status, __version__  # noqa: E402

cfg = tuning.Config(rumble=2.5, right_same=False, r_curve=1.41, light_mode="colour",
                    light_colour="#4fc3f7",
                    buttons={"PADDLE_L1": "A", "PADDLE_L2": "macro:1", "PADDLE_R2": "RS",
                             "G1": "key:F5"},
                    macros={"1": "A 60, wait 120, B+X 80"})
tuning.save(cfg)
(tuning.CONFIG_PATH.parent / "welcomed").write_text("1\n")
status.write({
    "connected": True, "connection": "wireless", "battery": 82, "charging": 2,
    "controllers": [{"player": 1, "name": "SCUF Envision Pro V2", "firmware": "0.28.133",
                     "ids": "1b1c:3a08", "layout": "known", "connection": "wireless",
                     "battery": 82, "charging": 2, "hours_left": 9.5,
                     "power": ["draining", ""],
                     "signal": {"bars": 3, "words": "strong", "ms": 8, "missed": 0, "of": 20},
                     "dropouts": 0, "sleep": 15}],
    "unrecognised": [], "profile": None, "profile_name": "All games (default)",
    "choice": "auto", "game": None, "version": __version__, "playing": True,
    "desktop": False, "light": "#4fc3f7"})

from PySide6.QtWidgets import QApplication, QTabWidget  # noqa: E402
from buff import ui, device, theme, report  # noqa: E402

ui.driver_active = lambda: True
ui.driver_installed = lambda: True
device.gamepad_hidraw = lambda: None  # never read a real controller for this
app = QApplication(sys.argv)
theme.start(app)
w = ui.MainWindow()
w.resize(1040, 969)
w.show()
for _ in range(5):
    app.processEvents()
tabs = w.centralWidget().findChild(QTabWidget)

# Test tab: A, RB, P4 held, right trigger most of the way, left stick pushed up-left
w.test.show_state(report.State(lx=-11469, ly=-9830, rt=716, pressed={"A", "RB", "PADDLE_R2"}))
w.test.update_readings()
w.test.note.setText("Press a button to see it light up. Rest the sticks to check for drift.")
for name, index in (("test", 0), ("settings", 1)):
    tabs.setCurrentIndex(index)
    for _ in range(10):
        app.processEvents()
    w.grab().save(os.path.join(out, f"{name}.png"))

# The Quick Menu, with pretend sound levels
from buff import audio, micfilter, overlay  # noqa: E402

audio.output_in_use, audio.source = lambda: "headset", lambda: "mic"
audio.volume = lambda kind, _name: 80 if kind == "sink" else 120
audio.muted = lambda _kind, _name: False
audio.app_volumes = lambda: {"game": (100, False), "chat": (60, False)}
micfilter.voices_available = lambda: True
overlay.target_screen = app.primaryScreen
panel = overlay.Panel()
panel.shortcut = "G1"
panel.open()
panel.menu.row = panel.menu.ROWS.index("volume")
panel.grab().save(os.path.join(out, "quick-menu.png"))
print("saved", out)
