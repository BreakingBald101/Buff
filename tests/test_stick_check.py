"""The stick check's suggestions: a dead zone from drift, Full push at from reach."""

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from buff import ui  # noqa: E402

app = QApplication.instance() or QApplication([])


def check(worst, edge):
    d = ui.DriftCheck(QWidget())
    d.worst = worst
    d.edge = edge
    d.report()
    return d


def test_worn_stick_gets_a_lower_full_push():
    d = check({"Left": 0.004, "Right": 0.03},
              {"Left": [0.99] * 16, "Right": [0.9] * 15 + [0.86]})
    assert d.suggested == 0.04
    assert d.outer == {"Left": 1.0, "Right": 0.83}
    assert d.apply_button.isVisibleTo(d)


def test_healthy_sticks_need_nothing():
    d = check({"Left": 0.002, "Right": 0.004}, {"Left": [1.0] * 16, "Right": [1.2] * 16})
    assert d.suggested == 0.0 and d.outer == {"Left": 1.0, "Right": 1.0}
    assert not d.apply_button.isVisibleTo(d)


def test_not_rolled_round_means_no_reach_suggestion():
    d = check({"Left": 0.0, "Right": 0.0}, {"Left": [0.9] * 4 + [0.0] * 12, "Right": [0.0] * 16})
    assert d.outer == {"Left": None, "Right": None}
    assert "weren't rolled" in d.text.text()


def test_right_stick_rows_hide_when_both_sticks_share_settings():
    page = ui.SettingsPage()
    rows = page.right_rows
    page.show_config(ui.tuning.Config(right_same=True))
    assert not any(page.sticks_form.isRowVisible(w) for _, w in rows)
    page.show_config(ui.tuning.Config(right_same=False))
    assert all(page.sticks_form.isRowVisible(w) for _, w in rows)
    page.right_same.setChecked(True)
    assert not any(page.sticks_form.isRowVisible(w) for _, w in rows)
