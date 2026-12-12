"""A drawn controller that lights up: the control to press, the ones done, live presses."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

W, H = 1000, 700

ACCENT = QColor("#4fc3f7")
DONE = QColor("#66bb6a")
PRESSED = QColor("#ffffff")
PART = QColor("#2b2f36")
PART_EDGE = QColor("#59606b")
TEXT = QColor("#c9d1d9")

FACE = {  # id: (centre, letter colour)
    "Y": ((705, 165), QColor("#f2c94c")),
    "X": ((655, 215), QColor("#4f9cf2")),
    "B": ((755, 215), QColor("#eb5757")),
    "A": ((705, 265), QColor("#6fcf74")),
}
ROUND = {  # id: (centre, radius, label)
    "VIEW": ((445, 200), 15, "⧉"),
    "MENU": ((555, 200), 15, "≡"),
    "HOME": ((500, 140), 24, "S"),
}
STICKS = {"LS": (300, 215), "RS": (605, 335)}
STICK_R = 52
DPAD = (395, 335)
DPAD_ARMS = {"DUP": (0, -1), "DDOWN": (0, 1), "DLEFT": (-1, 0), "DRIGHT": (1, 0)}
BUMPERS = {"LB": QRectF(205, 74, 190, 30), "RB": QRectF(605, 74, 190, 30)}
TRIGGERS = {"LT": QRectF(235, 14, 130, 52), "RT": QRectF(635, 14, 130, 52)}
# Back view, drawn as if the controller were see-through: left hand still on the left.
SIDE_BUTTONS = {"SAX_L": QRectF(128, 240, 30, 80), "SAX_R": QRectF(842, 240, 30, 80)}
PADDLES = {  # id: (centre, tilt in degrees)
    "PADDLE_LO": ((235, 420), 12), "PADDLE_LI": ((320, 440), 18),
    "PADDLE_RI": ((680, 440), -18), "PADDLE_RO": ((765, 420), -12),
}
ARROWS = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}


class ControllerView(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setMinimumSize(560, 392)
        self.target: str | None = None  # control to light up
        self.arrow = ""  # direction arrow on a stick
        self.done: set[str] = set()
        self.pressed: set[str] = set()
        self.triggers = {"LT": 0.0, "RT": 0.0}
        self.sticks: dict[str, tuple[float, float]] = {}
        self.extras: list[str] = []  # labels of paddles found so far
        self.extras_target = False
        self.flash: str | None = None  # briefly shown after a correct press
        self.back = False  # draw the back of the controller instead of the front
        self.extras_title = "Back paddles and side buttons"
        self.extras_done = True  # outline found extras in green (mapping run)
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(33)

    def _tick(self) -> None:
        self._phase = (self._phase + 0.08) % (2 * math.pi)
        self.update()

    # -- drawing -------------------------------------------------------------

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = min(self.width() / W, self.height() / H)
        p.translate((self.width() - W * scale) / 2, (self.height() - H * scale) / 2)
        p.scale(scale, scale)
        self._body(p)
        if self.back:
            self._back(p)
            p.end()
            return
        for cid, r in TRIGGERS.items():
            self._trigger(p, cid, r)
        for cid, r in BUMPERS.items():
            self._rect(p, cid, r, 15, cid)
        for cid, ((x, y), colour) in FACE.items():
            self._circle(p, cid, x, y, 25, cid, colour)
        for cid, ((x, y), rad, label) in ROUND.items():
            self._circle(p, cid, x, y, rad, label, TEXT)
        for cid, (x, y) in STICKS.items():
            self._stick(p, cid, x, y)
        self._dpad(p)
        self._extras(p)
        p.end()

    def _glow(self) -> QColor:
        c = QColor(ACCENT)
        c.setAlphaF(0.55 + 0.45 * math.sin(self._phase))
        return c

    def _style(self, p: QPainter, cid: str, fill: QColor = PART) -> None:
        if cid in self.pressed or cid == self.flash:
            p.setBrush(PRESSED if cid in self.pressed else DONE)
        else:
            p.setBrush(fill)
        if cid == self.target:
            p.setPen(QPen(self._glow(), 7))
        elif cid in self.done:
            p.setPen(QPen(DONE, 3))
        else:
            p.setPen(QPen(PART_EDGE, 2))

    def _label(self, p: QPainter, rect: QRectF, text: str, colour: QColor, cid: str, size=14):
        p.setPen(QColor("#111") if cid in self.pressed else colour)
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
            self._label(p, QRectF(0, 620, W, 40), "any other back or side button", ACCENT, "", 14)

    def _body(self, p: QPainter) -> None:
        main = QPainterPath()
        main.addRoundedRect(QRectF(165, 95, 670, 310), 150, 150)
        for x in (140, 620):
            grip = QPainterPath()
            grip.addEllipse(QRectF(x, 235, 240, 350))
            main = main.united(grip)
        g = QLinearGradient(0, 95, 0, 585)
        g.setColorAt(0, QColor("#3a3f47"))
        g.setColorAt(1, QColor("#1d2025"))
        p.setBrush(QBrush(g))
        p.setPen(QPen(QColor("#4a505a"), 3))
        p.drawPath(main)

    def _rect(self, p, cid, r: QRectF, radius, label) -> None:
        self._style(p, cid)
        p.drawRoundedRect(r, radius, radius)
        self._label(p, r, label, TEXT, cid, 11)

    def _circle(self, p, cid, x, y, rad, label, colour) -> None:
        self._style(p, cid)
        p.drawEllipse(QPointF(x, y), rad, rad)
        self._label(p, QRectF(x - rad, y - rad, 2 * rad, 2 * rad), label, colour, cid, rad * 0.55)

    def _trigger(self, p, cid, r: QRectF) -> None:
        self._style(p, cid)
        p.drawRoundedRect(r, 12, 12)
        level = self.triggers.get(cid, 0.0)
        if level > 0.01:
            fill = QRectF(r.left() + 4, r.bottom() - 4 - (r.height() - 8) * level,
                          r.width() - 8, (r.height() - 8) * level)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ACCENT)
            p.drawRoundedRect(fill, 8, 8)
        self._label(p, r, cid, TEXT, cid, 12)

    def _stick(self, p, cid, x, y) -> None:
        self._style(p, cid, QColor("#24272d"))
        p.drawEllipse(QPointF(x, y), STICK_R, STICK_R)
        dx, dy = self.sticks.get(cid, (0.0, 0.0))
        cap = QPointF(x + dx * STICK_R * 0.55, y + dy * STICK_R * 0.55)
        p.setPen(QPen(PART_EDGE, 2))
        p.setBrush(PRESSED if cid in self.pressed else QColor("#363b43"))
        p.drawEllipse(cap, 30, 30)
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

    def _dpad(self, p) -> None:
        cx, cy = DPAD
        for cid, (ax, ay) in DPAD_ARMS.items():
            if ax:
                r = QRectF(cx + (6 if ax > 0 else -42), cy - 15, 36, 30)
            else:
                r = QRectF(cx - 15, cy + (6 if ay > 0 else -42), 30, 36)
            self._style(p, cid)
            p.drawRoundedRect(r, 6, 6)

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
                self._label(p, r, label, TEXT, cid, 11)
