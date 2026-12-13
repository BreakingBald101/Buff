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

from PySide6.QtWidgets import QApplication, QTabWidget  # noqa: E402

from buff import tray, ui  # noqa: E402
from buff.macro_dialog import MacroDialog  # noqa: E402

app = QApplication(sys.argv)
app.setStyleSheet(ui.calibrate.STYLE)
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
print(f"app OK: {tabs.count()} tabs, macro editor, tray icon")
