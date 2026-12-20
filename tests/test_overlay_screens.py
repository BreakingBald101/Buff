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


def _panel(monkeypatch, height, position):
    """A menu without layer shell (as on GNOME), on a game's monitor this tall."""
    from PySide6.QtCore import QRect
    from buff import quickmenu, tuning

    class Screen:
        def availableGeometry(self):
            return QRect(1920, 100, 1920, height)

        def name(self):
            return "game"
    monkeypatch.setattr(overlay, "target_screen", Screen)
    monkeypatch.setattr(overlay, "make_layer", lambda *_a: False)
    monkeypatch.setattr(quickmenu.audio, "output_in_use", lambda: None)
    monkeypatch.setattr(quickmenu.audio, "source", lambda: None)
    cfg = tuning.Config(menu_position=position)
    monkeypatch.setattr(quickmenu.tuning, "load", lambda _p: cfg)
    panel = overlay.Panel()
    panel.open()
    return panel


def test_every_page_fits_the_games_monitor_wherever_the_menu_is(monkeypatch):
    for height in (600, 1080, 2160):
        for position in ("top_left", "left", "center", "bottom", "bottom_right"):
            panel = _panel(monkeypatch, height, position)
            for page in ("sticks", "main", "controller", "sound"):
                panel.menu.go(page)
                panel.fit()
                assert panel.y() >= 100 and panel.y() + panel.height() <= 100 + height, \
                    (height, position, page, panel.y(), panel.height())
            panel.close_menu()


def test_the_chosen_row_stays_when_rows_come_and_go(monkeypatch):
    panel = _panel(monkeypatch, 1080, "center")
    two = {"controllers": [{"player": 1}, {"player": 2}]}
    monkeypatch.setattr(panel.menu, "player_note", lambda: dict(two))
    panel.refresh()
    assert "find" in panel.menu.ROWS
    panel.menu.row = panel.menu.ROWS.index("volume")
    tall = panel.height()
    monkeypatch.setattr(panel.menu, "player_note", lambda: {"controllers": [{"player": 1}]})
    panel.refresh()
    assert panel.menu.ROWS[panel.menu.row] == "volume" and panel.height() < tall
    panel.close_menu()
