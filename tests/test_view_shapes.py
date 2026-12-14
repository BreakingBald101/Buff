"""Each make's drawn controller: every control sits on the body and none overlap."""

import itertools
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QPointF, QRectF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from buff import view  # noqa: E402

APP = QApplication.instance() or QApplication([])


def parts(sh: view.Shape) -> dict[str, QRectF]:
    """Each control's box."""
    def box(x, y, r):
        return QRectF(x - r, y - r, 2 * r, 2 * r)
    out = {cid: box(x, y, 25) for cid, (x, y) in sh.face.items()}
    out.update({cid: box(x, y, view.STICK_R) for cid, (x, y) in sh.sticks.items()})
    out["DPAD"] = box(*sh.dpad, max(sh.dpad_well, 48 + sh.dpad_spread))
    if sh.face_well:
        out["FACE_WELL"] = box(sh.face["Y"][0], (sh.face["Y"][1] + sh.face["A"][1]) / 2, sh.face_well)
    out.update({cid: box(x, y, 17) for cid, ((x, y), _t) in sh.pills.items()})
    out["HOME"] = box(*sh.home[0], sh.home[1])
    if sh.share:
        out["SHARE"] = box(*sh.share, 15)
    if sh.touchpad is not None:
        out["TOUCHPAD"] = sh.touchpad
    return out


@pytest.mark.parametrize("family", ["xbox", "playstation", "nintendo"])
def test_controls_on_the_body_and_apart(family):
    sh = view.SHAPES[family]
    body = view.body_path(sh.body)
    boxes = parts(sh)
    for cid, r in boxes.items():
        for corner in (r.topLeft(), r.topRight(), r.bottomLeft(), r.bottomRight()):
            assert body.contains(corner), (family, cid)
    for (a, ra), (b, rb) in itertools.combinations(boxes.items(), 2):
        if "FACE_WELL" in (a, b) and {a, b} & set(sh.face):  # the face buttons sit in it
            continue
        if "TOUCHPAD" in (a, b):  # the only square part
            assert not ra.adjusted(2, 2, -2, -2).intersects(rb), (family, a, b)
        else:  # round parts: their centres further apart than their radii
            gap = QPointF(ra.center() - rb.center())
            assert (gap.x() ** 2 + gap.y() ** 2) ** 0.5 > (ra.width() + rb.width()) / 2, (family, a, b)


def test_each_make_its_own_outline():
    paths = {k: view.body_path(k) for k in ("scuf", "xbox", "playstation", "nintendo")}
    assert len({p.boundingRect().getRect() for p in paths.values()}) == 4
    for p in paths.values():  # all on the canvas
        assert QRectF(0, 0, view.W, view.H).contains(p.boundingRect())


def test_view_follows_the_family_and_draws():
    v = view.ControllerView()
    v.resize(500, 350)
    assert v.shape is view.SHAPES["scuf"]
    for fam in ("xbox", "playstation", "nintendo", "other", "unknown", None):
        v.family = fam
        v.only = None if fam is None else {"A", "B", "X", "Y", "HOME", "SHARE"}
        v.labels = view.FAMILY_GLYPHS.get(fam or "", {})
        v.pressed = {"A", "SHARE", "VIEW"}
        assert not v.grab().isNull()
    v.family = "unknown"
    assert v.shape is view.SHAPES["scuf"]
    v.family = "xbox"
    assert v.shape.sticks["LS"][1] < v.shape.sticks["RS"][1]  # left stick sits higher
    assert QPointF(*v.shape.sticks["LS"]) != QPointF(*view.SHAPES["scuf"].sticks["LS"])
