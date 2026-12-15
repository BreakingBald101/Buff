"""The overlay keeps which monitor a pop-up is on by name, never Qt's screen object (Qt
deletes that when a monitor goes away or is re-made, and reading it then crashed)."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from buff import overlay  # noqa: E402

APP = QApplication.instance() or QApplication([])


def test_a_pop_up_is_set_up_again_when_monitors_change(monkeypatch):
    screen = QApplication.primaryScreen()
    monkeypatch.setattr(overlay, "target_screen", lambda: screen)
    setups = []
    monkeypatch.setattr(overlay, "make_layer", lambda w, a, m, s: setups.append(s) or True)
    w = QWidget()
    w.setProperty("layer_shell", True)
    assert overlay.onto_game(w, 0, (0, 0, 0, 0))
    kept = w.property("on_screen")
    assert isinstance(kept, str) and kept.endswith(screen.name())  # a name, not the object
    assert overlay.screen_named(kept) is screen
    overlay.onto_game(w, 0, (0, 0, 0, 0))
    assert len(setups) == 1  # same monitor: nothing to do
    overlay.screens_changed()  # a monitor came or went (a game changed the display mode)
    assert overlay.screen_named(kept) is None  # the old one isn't trusted any more
    overlay.onto_game(w, 0, (0, 0, 0, 0))
    assert len(setups) == 2  # set up again on a live screen


def test_placing_never_uses_a_screen_that_has_gone(monkeypatch):
    w = QWidget()
    w.resize(100, 50)
    w.setProperty("on_screen", "0:a monitor that was unplugged")
    overlay._place(w, "right")  # falls back to the main monitor
    for odd in (None, 5, "no colon", ""):
        assert overlay.screen_named(odd) is None
