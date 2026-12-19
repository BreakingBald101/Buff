"""A drawn controller that lights up: the control to press, the ones done, live presses."""

from __future__ import annotations

import math
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen,
                           QTransform, QRadialGradient, QPixmap)
from PySide6.QtWidgets import QWidget

W, H = 1000, 700

# Colours come from the theme (see refresh_colours); these are the dark defaults.
ACCENT = QColor("#4fc3f7")
DONE = QColor("#66bb6a")
PRESSED = QColor("#ffffff")
PRESSED_INK = QColor("#111111")
PART = QColor("#2b2f36")
PART_EDGE = QColor("#59606b")
LABEL = QColor("#c9d1d9")  # writing on the controller's parts
TEXT = QColor("#c9d1d9")  # writing beside the controller
INK = QColor("#8b949e")  # small symbols (SCUF, Player, View, Menu)
FACE_FILL = QColor("#16181c")
RECESS = QColor("#15171b")
GRILLE = QColor("#262a30")
STICK_BASE = QColor("#24272d")
STICK_CAP = QColor("#363b43")
WELL = QColor("#2a2e35")
BODY_TOP, BODY_BOTTOM, BODY_EDGE = QColor("#3a3f47"), QColor("#1d2025"), QColor("#4a505a")

# Positions follow the SCUF Envision Pro V2: d-pad top left, face buttons top right, the
# two sticks side by side below them, the SCUF button between the sticks with the Player
# button under it, and the G1-G5 strip along the bottom edge.
LETTER = QColor("#9aa0a6")  # the face buttons are black with grey letters
FACE = {"Y": (731, 186), "X": (684, 230), "B": (784, 232), "A": (737, 277)}
ROUND = {  # id: (centre, radius, label)
    "HOME": ((505, 330), 22, ""),  # drawn with its logo below
}
PILLS = {  # View and Menu: small upright pills, each tilted a little outwards
    "VIEW": ((362, 174), -18),
    "MENU": ((650, 180), 15),
}
STICK_RING = QColor("#f07a2a")
STICKS = {"LS": (373, 334), "RS": (636, 334)}
STICK_R = 54
DPAD = (272, 226)
DPAD_ARMS = {"DUP": (0, -1), "DDOWN": (0, 1), "DLEFT": (-1, 0), "DRIGHT": (1, 0)}
BUMPERS = {"LB": QRectF(170, 78, 190, 26), "RB": QRectF(640, 78, 190, 26)}
TRIGGERS = {"LT": QRectF(200, 16, 130, 52), "RT": QRectF(670, 16, 130, 52)}
LIGHTS = QRectF(402, 130, 210, 92)  # the honeycomb grille between View and Menu (not lit)
PLAYER = QRectF(478, 377, 54, 22)  # the oval Player button under the SCUF button
G_KEYS = {f"G{i}": QRectF(326 + (i - 1) * 72, 444, 58, 22) for i in range(1, 6)}
# The back and sides, in a row under the front, as you hold the controller.
BACK_ROW = [("SAX_L", "S1"), ("PADDLE_L1", "P1"), ("PADDLE_L2", "P2"), ("", ""),
            ("PADDLE_R1", "P3"), ("PADDLE_R2", "P4"), ("SAX_R", "S2")]
# Back view (hidden-button finder), drawn as if see-through: left hand still on the left.
SIDE_BUTTONS = {"SAX_L": QRectF(100, 205, 28, 80), "SAX_R": QRectF(872, 205, 28, 80)}
PADDLES = {  # id: (centre, tilt in degrees)
    "PADDLE_LO": ((215, 430), 12), "PADDLE_LI": ((300, 410), 18),
    "PADDLE_RI": ((700, 410), -18), "PADDLE_RO": ((785, 430), -12),
}
ARROWS = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}

# ---- the controller's outline and layout ----------------------------------------------------

@dataclass
class Shape:
    body: str                                   # which outline (see ControllerView._body)
    face: dict                                  # "A".."Y" -> centre
    sticks: dict                                # "LS"/"RS" -> centre
    dpad: tuple
    bumpers: dict
    triggers: dict
    pills: dict                                 # "VIEW"/"MENU" -> (centre, tilt)
    home: tuple = ((505, 330), 22)


SHAPES = {
    "scuf": Shape("scuf", FACE, STICKS, DPAD, BUMPERS, TRIGGERS, PILLS, ROUND["HOME"][:2]),
}


# Left halves, from the top centre round the grip to the underside.
_OUTLINES = {
    "scuf": ((500, 106), [
        (420, 106, 330, 97, 243, 105), (173, 111, 129, 156, 116, 230),
        (100, 318, 81, 415, 100, 510), (114, 586, 194, 615, 250, 553),
        (292, 507, 293, 479, 329, 478), (376, 478, 450, 478, 500, 478)]),
}


def body_path(kind: str) -> QPainterPath:
    start, curves = _OUTLINES["scuf"]
    path = QPainterPath(QPointF(*start))
    for curve in curves:
        path.cubicTo(*curve)
    mirror = QTransform(-1, 0, 0, 1, W, 0)
    path.connectPath(mirror.map(path.toReversed()))
    path.closeSubpath()
    return path


def _vertical(y, height, *colours):
    gradient = QLinearGradient(0, y, 0, y + height)
    for i, colour in enumerate(colours):
        gradient.setColorAt(i / (len(colours) - 1), colour)
    return QBrush(gradient)


def _disc(p, at, radius, top, bottom, edge):
    p.setPen(QPen(edge, 1.6))
    p.setBrush(_vertical(at.y() - radius, radius * 2, top, bottom))
    p.drawEllipse(at, radius, radius)


def refresh_colours() -> None:
    """Take the colours from the theme: the app's palette and the chosen shell."""
    from buff import theme
    from buff.theme import T
    g = globals()
    sh = T.shell
    light_shell = theme._lum(sh.part) > 0.5
    g.update(
        ACCENT=QColor(T.accent), DONE=QColor(T.good), TEXT=QColor(T.text),
        PRESSED=QColor("#1f2328" if light_shell else "#ffffff"),
        PRESSED_INK=QColor("#ffffff" if light_shell else "#111111"),
        PART=QColor(sh.part), PART_EDGE=QColor(sh.part_edge),
        LABEL=QColor("#2a2e34" if light_shell else "#c9d1d9"),
        INK=QColor(sh.ink), FACE_FILL=QColor(sh.face), RECESS=QColor(sh.recess),
        LETTER=QColor(sh.letter),
        GRILLE=QColor(theme._mix(sh.part, sh.recess, 0.4)),
        STICK_BASE=QColor(theme._mix(sh.part, sh.recess, 0.5)),
        STICK_CAP=QColor(theme._mix(sh.part, "#ffffff" if not light_shell else "#000000", 0.08)),
        WELL=QColor(theme._mix(sh.part, sh.recess, 0.2)),
        BODY_TOP=QColor(sh.top), BODY_BOTTOM=QColor(sh.bottom), BODY_EDGE=QColor(sh.edge),
        STICK_RING=QColor(T.look.ring) if T.look.ring != "auto" else None,
    )


class ControllerView(QWidget):
    clicked = Signal(str)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and getattr(self, "interactive", False):
            for key, rect in reversed(list(getattr(self, "hit_boxes", {}).items())):
                if rect.contains(event.position()):
                    self.clicked.emit(key)
                    return
        super().mousePressEvent(event)

    def hit(self, painter, key, rect):
        if getattr(self, "interactive", False):
            self.hit_boxes[key] = painter.transform().mapRect(rect)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setMinimumSize(430, 285)
        self.target: str | None = None  # control to light up
        self.arrow = ""  # direction arrow on a stick
        self.done: set[str] = set()
        self.pressed: set[str] = set()
        self.triggers = {"LT": 0.0, "RT": 0.0}
        self.sticks: dict[str, tuple[float, float]] = {}
        # what the game gets after the settings (None: don't show)
        self.out_sticks: dict[str, tuple[float, float]] | None = None
        self.out_triggers: dict[str, float] | None = None
        self.extras: list[str] = []  # labels of paddles found so far
        self.extras_target = False
        self.flash: str | None = None  # briefly shown after a correct press
        self.back = False  # draw the back of the controller instead of the front
        self.extras_title = "Back paddles and side buttons"
        self.extras_done = True  # outline found extras in green (mapping run)
        self.back_row = False  # draw the paddles and side buttons in a row under the front
        self.light: QColor | None = None  # colour shown on the honeycomb light panel
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(33)

    @property
    def shape(self) -> Shape:
        return SHAPES["scuf"]

    def _tick(self) -> None:
        self._phase = (self._phase + 0.08) % (2 * math.pi)
        self.update()

    # -- drawing -------------------------------------------------------------

    def paintEvent(self, _event) -> None:
        self.hit_boxes = {}
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = min(self.width() / W, self.height() / H)
        p.translate((self.width() - W * scale) / 2, (self.height() - H * scale) / 2)
        p.scale(scale, scale)
        refresh_colours()
        sh = self.shape
        self._body(p, sh.body)
        if self.back:
            self._back(p)
            p.end()
            return
        if getattr(self, "interactive", False):
            for key, r in sh.bumpers.items():
                self.hit(p, key, r)
            for key, (x, y) in sh.face.items():
                self.hit(p, key, QRectF(x-26, y-26, 52, 52))
            for key, ((x, y), _) in sh.pills.items():
                self.hit(p, key, QRectF(x-23, y-20, 46, 40))
            for key, (x, y) in sh.sticks.items():
                self.hit(p, key, QRectF(x-49, y-49, 98, 98))
            (x, y), r = sh.home
            self.hit(p, "HOME", QRectF(x-r, y-r, 2*r, 2*r))
            for key, r in dict(G_KEYS, PROFILE=PLAYER).items():
                self.hit(p, key, r)
        for cid, r in sh.triggers.items():
            self._trigger(p, cid, r)
        for cid, r in sh.bumpers.items():
            self._rect(p, cid, r, 15, cid)
        for cid, (x, y) in sh.face.items():
            self._circle(p, cid, x, y, 25, cid, LETTER, FACE_FILL)
        for cid, ((x, y), tilt) in sh.pills.items():
            self._pill(p, cid, x, y, tilt)
        (hx, hy), hr = sh.home
        self._circle(p, "HOME", hx, hy, hr, "", LABEL)
        for cid, (x, y) in sh.sticks.items():
            self._stick(p, cid, x, y)
        self._dpad(p, sh.dpad)
        self._front_extras(p)
        if self.back_row:
            self._back_row(p)
        else:
            self._extras(p)
        p.end()

    def _front_extras(self, p: QPainter) -> None:
        """The light panel, the Player button and the G1-G5 strip."""
        p.setPen(QPen(PART_EDGE, 2))
        p.setBrush(GRILLE)
        p.drawRoundedRect(LIGHTS, 10, 10)
        p.setPen(QPen(QColor(0, 0, 0, 60), 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        for row in range(5):
            for col in range(12):
                x = LIGHTS.left() + 14 + col * 16 + (8 if row % 2 else 0)
                y = LIGHTS.top() + 14 + row * 16
                if x < LIGHTS.right() - 8:
                    p.drawEllipse(QPointF(x, y), 6, 6)
        self._rect(p, "PROFILE", PLAYER, 11, "")
        self._home_logo(p)
        self._player_logo(p)
        strip = QRectF(312, 437, 376, 36)
        p.setPen(QPen(PART_EDGE, 2))
        p.setBrush(RECESS)
        p.drawRoundedRect(strip, 8, 8)
        if self.light:  # the controller's light: the strip's edge and a glow below it
            glow = QLinearGradient(0, strip.bottom(), 0, strip.bottom() + 46)
            top = QColor(self.light)
            top.setAlphaF(0.55)
            end = QColor(self.light)
            end.setAlphaF(0.0)
            glow.setColorAt(0, top)
            glow.setColorAt(1, end)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(glow))
            p.drawRect(QRectF(strip.left() + 6, strip.bottom(), strip.width() - 12, 46))
            p.setPen(QPen(QColor(self.light), 4))
            p.drawLine(QPointF(strip.left() + 8, strip.bottom() - 2),
                       QPointF(strip.right() - 8, strip.bottom() - 2))
        for cid, r in G_KEYS.items():
            self._rect(p, cid, r, 8, cid)

    def _ink(self, cid: str) -> QColor:
        return PRESSED_INK if cid in self.pressed else INK

    def _home_logo(self, p: QPainter) -> None:
        """The SCUF button's mark: a ring open at the top, with an 'i' inside."""
        (x, y), _r, _l = ROUND["HOME"]
        ink = self._ink("HOME")
        p.setPen(QPen(ink, 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(x - 11, y - 9, 22, 22), 120 * 16, 300 * 16)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ink)
        p.drawRect(QRectF(x - 2.2, y - 11, 4.4, 4))  # the i's dot
        p.drawRect(QRectF(x - 2.2, y - 5, 4.4, 10))  # and its stem

    def _player_logo(self, p: QPainter) -> None:
        """The Player button's small person symbol."""
        c = PLAYER.center()
        ink = self._ink("PROFILE")
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ink)
        p.drawEllipse(QPointF(c.x(), c.y() - 3), 3, 3)
        p.drawRoundedRect(QRectF(c.x() - 5.5, c.y() + 1, 11, 5), 2.5, 2.5)

    def _back_row(self, p: QPainter) -> None:
        width, gap = 86, 16
        row = BACK_ROW
        f = QFont()
        f.setPointSizeF(12)
        p.setFont(f)
        p.setPen(TEXT)
        p.drawText(QRectF(0, 594, W, 24), Qt.AlignmentFlag.AlignCenter,
                   "Sides and back paddles, as you hold it")
        x0 = (W - len(row) * (width + gap) + gap) / 2
        for i, (cid, label) in enumerate(row):
            if not cid:
                continue
            r = QRectF(x0 + i * (width + gap), 626, width, 44)
            self.hit(p, cid, r)
            self._style(p, cid)
            p.drawRoundedRect(r, 14 if label.startswith("S") else 22, 22)
            self._label(p, r, label, LABEL, cid, 13)

    def _glow(self) -> QColor:
        c = QColor(ACCENT)
        c.setAlphaF(0.55 + 0.45 * math.sin(self._phase))
        return c

    def _style(self, p: QPainter, cid: str, fill: QColor | QBrush | None = None) -> None:
        if cid in self.pressed or cid == self.flash:
            p.setBrush(PRESSED if cid in self.pressed else DONE)
        else:
            p.setBrush(fill if fill is not None else PART)
        if cid == self.target:
            p.setPen(QPen(self._glow(), 7))
        elif cid in self.done:
            p.setPen(QPen(DONE, 3))
        else:
            p.setPen(QPen(PART_EDGE, 2))

    def _label(self, p: QPainter, rect: QRectF, text: str, colour: QColor, cid: str, size=14):
        p.setPen(PRESSED_INK if cid in self.pressed else colour)
        f = QFont()
        f.setPointSizeF(size)
        f.setBold(True)
        p.setFont(f)
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def _back(self, p: QPainter) -> None:
        f = QFont()
        f.setPointSizeF(13)
        p.setFont(f)
        p.setPen(TEXT)
        p.drawText(QRectF(0, 20, W, 30), Qt.AlignmentFlag.AlignCenter,
                   "The back, as if the controller were see-through (left hand still on the left)")
        for cid, r in SIDE_BUTTONS.items():
            self._style(p, cid)
            p.drawRoundedRect(r, 12, 12)
        for cid, ((x, y), tilt) in PADDLES.items():
            p.save()
            p.translate(x, y)
            p.rotate(tilt)
            self._style(p, cid)
            p.drawRoundedRect(QRectF(-20, -70, 40, 140), 20, 20)
            p.restore()
        if self.target == "OTHER":
            self._label(p, QRectF(0, 630, W, 40), "any other back or side button", ACCENT, "", 14)

    def _body(self, p: QPainter, kind: str = "scuf") -> None:
        # Cache the static finish at screen resolution. Only controls change per frame.
        ratio = p.deviceTransform().m11()
        key = (kind, round(ratio, 4), BODY_TOP.rgba(), ACCENT.rgba())
        if getattr(self, "_finish_key", None) != key:
            pix = QPixmap(math.ceil(W * ratio), math.ceil(H * ratio))
            pix.fill(Qt.GlobalColor.transparent)
            layer = QPainter(pix)
            layer.scale(ratio, ratio)
            layer.setRenderHint(QPainter.RenderHint.Antialiasing)
            try:
                self._finish(layer, kind)
            finally:
                layer.end()
            pix.setDevicePixelRatio(ratio)
            self._finish_key, self._finish_pix = key, pix
        p.drawPixmap(QPointF(0, 0), self._finish_pix)

    def _finish(self, p, kind):
        main = body_path(kind)
        p.setPen(Qt.PenStyle.NoPen)
        for width in range(38, 0, -4):
            p.setPen(QPen(QColor(0, 0, 0, 9), width))
            p.drawPath(main.translated(0, 14))
        p.setPen(QPen(BODY_BOTTOM.darker(180), 5))
        p.setBrush(BODY_BOTTOM.darker(155))
        p.drawPath(main.translated(0, 7))
        p.setPen(QPen(BODY_EDGE.lighter(120), 2))
        p.setBrush(_vertical(94, 485, BODY_TOP.lighter(142), BODY_TOP, BODY_BOTTOM,
                             BODY_BOTTOM.darker(120)))
        p.drawPath(main)
        p.save()
        p.setClipPath(main)
        for flip in (False, True):
            p.save()
            if flip:
                p.translate(W, 0)
                p.scale(-1, 1)
            seam = QPainterPath(QPointF(45, 200))
            seam.cubicTo(200, 239, 115, 398, 340, 488)
            seam.lineTo(335, 620)
            seam.lineTo(36, 620)
            seam.closeSubpath()
            p.setPen(QPen(QColor(0, 0, 0, 90), 3))
            p.setBrush(_vertical(270, 300, BODY_BOTTOM, BODY_BOTTOM.darker(143)))
            p.drawPath(seam)
            p.save()
            p.setClipPath(seam, Qt.ClipOperation.IntersectClip)
            p.setPen(QPen(QColor(255, 255, 255, 24), 1.6))
            p.drawPoints([QPointF(x + (y % 8), y) for y in range(208, 580, 4)
                          for x in range(64, 330, 8)])
            p.restore()
            light = QRadialGradient(170, 245, 250)
            light.setColorAt(0, QColor(255, 255, 255, 24))
            light.setColorAt(1, QColor(255, 255, 255, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(light)
            p.drawRect(QRectF(0, 80, 455, 520))
            p.restore()
        p.setBrush(Qt.BrushStyle.NoBrush)
        for width in range(32, 0, -4):
            p.setPen(QPen(QColor(0, 0, 0, 13), width))
            p.drawPath(main.translated(0, -6))
        p.setPen(QPen(QColor(255, 255, 255, 48), 3))
        p.drawPath(main.translated(0, 4))
        p.restore()

    def _rect(self, p, cid, r: QRectF, radius, label) -> None:
        self._style(p, cid, _vertical(r.y(), r.height(), PART.lighter(145), PART, RECESS))
        p.drawRoundedRect(r, radius, radius)
        self._label(p, r, label, LABEL, cid, 11)

    def _pill(self, p, cid, x, y, tilt) -> None:
        p.save()
        p.translate(x, y)
        p.rotate(tilt)
        self._style(p, cid, FACE_FILL)
        ink = self._ink(cid)
        p.drawRoundedRect(QRectF(-9, -17, 18, 34), 9, 9)
        if cid == "VIEW":  # two overlapping squares
            p.setPen(QPen(ink, 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(QRectF(-4.5, -5, 6, 5))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ink)
            p.drawRect(QRectF(-1.5, -2, 6, 5))
        else:  # three lines
            p.setPen(QPen(ink, 1.6))
            for dy in (-3.5, 0, 3.5):
                p.drawLine(QPointF(-4, dy), QPointF(4, dy))
        p.restore()

    def _circle(self, p, cid, x, y, rad, label, colour, fill: QColor | None = None) -> None:
        at = QPointF(x, y)
        _disc(p, at + QPointF(0, 1), rad + 3, RECESS.darker(170), RECESS, BODY_EDGE)
        base = fill or PART
        self._style(p, cid, _vertical(y - rad, 2 * rad, base.lighter(235), base, base.darker(130)))
        p.drawEllipse(at, rad, rad)
        if cid in self.pressed:
            p.setPen(QPen(ACCENT, 3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(at, rad + 3, rad + 3)
        self._label(p, QRectF(x - rad, y - rad, 2 * rad, 2 * rad), label, colour, cid, rad * .68)

    def _trigger(self, p, cid, r: QRectF) -> None:
        self._style(p, cid, _vertical(r.y(), r.height(), PART.lighter(145), PART, RECESS))
        path = QPainterPath(QPointF(r.left(), r.bottom()))
        path.lineTo(r.left() + 7, r.top() + 16)
        path.quadTo(r.left() + 10, r.top(), r.left() + 30, r.top())
        path.lineTo(r.right() - 30, r.top())
        path.quadTo(r.right() - 10, r.top(), r.right() - 7, r.top() + 16)
        path.lineTo(r.right(), r.bottom())
        path.closeSubpath()
        p.drawPath(path)
        p.save()
        p.setClipPath(path)
        level = self.triggers.get(cid, 0.0)
        if level > 0.01:
            fill = QRectF(r.left() + 4, r.bottom() - 4 - (r.height() - 8) * level,
                          r.width() - 8, (r.height() - 8) * level)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ACCENT)
            p.drawRoundedRect(fill, 8, 8)
        p.restore()
        if self.out_triggers is not None:  # what the game gets: a line across
            out = self.out_triggers.get(cid, 0.0)
            yline = r.bottom() - 4 - (r.height() - 8) * out
            p.setPen(QPen(ACCENT if out == 0 else PRESSED, 3))
            p.drawLine(QPointF(r.left() + 6, yline), QPointF(r.right() - 6, yline))
        self._label(p, r, cid, LABEL, cid, 12)

    def _stick(self, p, cid, x, y) -> None:
        at = QPointF(x, y)
        _disc(p, at, STICK_R + 9, BODY_TOP.lighter(120), BODY_BOTTOM.darker(140), BODY_EDGE)
        self._style(p, cid, _vertical(y - STICK_R, STICK_R * 2, RECESS.darker(170), PART))
        p.drawEllipse(at, STICK_R, STICK_R)
        rim = STICK_RING or QColor("#f07a2a")
        p.setPen(QPen(rim, 4))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(at, STICK_R - 4, STICK_R - 4)
        dx, dy = self.sticks.get(cid, (0.0, 0.0))
        cap = QPointF(x + dx * STICK_R * 0.55, y + dy * STICK_R * 0.55)
        active = cid in self.pressed or self.flash == cid
        _disc(p, cap + QPointF(0, 5), 43, STICK_BASE, RECESS.darker(155), RECESS)
        _disc(p, cap, 42, STICK_CAP.lighter(155), STICK_BASE, PART_EDGE)
        _disc(p, cap, 33, STICK_BASE, STICK_CAP.lighter(120), RECESS)
        if active:
            p.setBrush(PRESSED if cid in self.pressed else DONE)
            p.drawEllipse(cap, 33, 33)
        p.setPen(QPen(QColor(0, 0, 0, 85), 1.4))
        for i in range(56):
            a = i * math.tau / 56
            d = QPointF(math.cos(a), math.sin(a))
            p.drawLine(cap + d * 36, cap + d * 40)
        if self.out_sticks is not None:  # where the game sees the stick
            ox, oy = self.out_sticks.get(cid, (0.0, 0.0))
            p.setPen(QPen(ACCENT, 4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(x + ox * STICK_R * 0.55, y + oy * STICK_R * 0.55), 11, 11)
        if cid == self.target and self.arrow:
            ax, ay = ARROWS[self.arrow]
            pen = QPen(self._glow(), 8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            tip = QPointF(x + ax * (STICK_R + 38), y + ay * (STICK_R + 38))
            base = QPointF(x + ax * (STICK_R + 8), y + ay * (STICK_R + 8))
            p.drawLine(base, tip)
            for turn in (0.6, -0.6):
                ang = math.atan2(-ay, -ax) + turn
                p.drawLine(tip, QPointF(tip.x() + 18 * math.cos(ang), tip.y() + 18 * math.sin(ang)))

    def _dpad(self, p, centre: tuple = DPAD) -> None:
        cx, cy = centre
        at = QPointF(cx, cy)  # the round dish it sits in
        _disc(p, at, 63, BODY_BOTTOM.darker(130), BODY_EDGE.lighter(130), BODY_TOP)
        _disc(p, at, 60, BODY_TOP, BODY_BOTTOM, RECESS)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(PART)
        p.drawRect(QRectF(cx - 19, cy - 19, 38, 38))
        for cid, (ax, ay) in DPAD_ARMS.items():
            p.save()
            p.translate(cx, cy)
            p.rotate(math.degrees(math.atan2(ax, -ay)))
            start, end = 0, 49
            self.hit(p, cid, QRectF(-18, -end, 36, end-start))
            arm = QPainterPath(QPointF(-18, -end + 6))
            arm.quadTo(-18, -end, -12, -end)
            arm.lineTo(12, -end)
            arm.quadTo(18, -end, 18, -end + 6)
            arm.lineTo(18, -start - 17)
            arm.lineTo(0, -start)
            arm.lineTo(-18, -start - 17)
            arm.closeSubpath()
            self._style(p, cid, _vertical(-end, end, PART.lighter(150), PART, RECESS))
            p.drawPath(arm)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self._ink(cid))
            y = -end + 13
            p.drawPolygon([QPointF(0, y - 4), QPointF(-6, y + 3), QPointF(6, y + 3)])
            p.restore()

    def _extras(self, p) -> None:
        if not self.extras and not self.extras_target:
            return
        f = QFont()
        f.setPointSizeF(12)
        p.setFont(f)
        p.setPen(TEXT)
        p.drawText(QRectF(0, 600, W, 24), Qt.AlignmentFlag.AlignCenter, self.extras_title)
        items = [x if isinstance(x, tuple) else (x, x) for x in self.extras]
        if self.extras_target:
            items.append(("__next", "?"))
        width = min(90, (W - 12 * (len(items) - 1)) / len(items))
        x0 = (W - len(items) * (width + 12) + 12) / 2
        for i, (cid, label) in enumerate(items):
            r = QRectF(x0 + i * (width + 12), 632, width, 40)
            if label == "?":
                p.setBrush(PART)
                p.setPen(QPen(self._glow(), 5))
                p.drawRoundedRect(r, 20, 20)
                self._label(p, r, "next", ACCENT, cid, 11)
            else:
                self._style(p, cid)
                if cid not in self.pressed and cid != self.flash and self.extras_done:
                    p.setPen(QPen(DONE, 3))
                p.drawRoundedRect(r, 20, 20)
                self._label(p, r, label, LABEL, cid, 11)
