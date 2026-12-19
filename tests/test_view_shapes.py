"""The drawn SCUF: its outline fits the canvas and every way of showing it draws."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QRectF  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from buff import tuning, view  # noqa: E402

APP = QApplication.instance() or QApplication([])


def test_the_outline_is_on_the_canvas():
    path = view.body_path("scuf")
    assert QRectF(0, 0, view.W, view.H).contains(path.boundingRect())


def test_the_controls_sit_on_the_body():
    sh = view.SHAPES["scuf"]
    body = view.body_path(sh.body)
    centres = [*sh.face.values(), *sh.sticks.values(), sh.dpad, sh.home[0],
               *(at for at, _tilt in sh.pills.values())]
    for x, y in centres:
        assert body.contains(QRectF(x - 1, y - 1, 2, 2).center())


@pytest.mark.parametrize("back,back_row", [(False, False), (True, False), (False, True)])
def test_every_view_draws(back, back_row):
    v = view.ControllerView()
    v.resize(500, 350)
    v.back, v.back_row = back, back_row
    v.light = QColor("#ff8800")
    v.pressed = {"A", "VIEW", "G1", *tuning.EXTRA_BUTTONS}
    v.triggers = {"LT": 0.5, "RT": 1.0}
    v.sticks = {"LS": (0.3, -0.2), "RS": (0.0, 1.0)}
    assert not v.grab().isNull()
