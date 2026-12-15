"""A drawn controller that lights up: the control to press, the ones done, live presses."""

from __future__ import annotations

import math
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen,
                           QTransform)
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
STICK_R = 48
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

# What each make prints on its buttons (Buff's names are positions).
FAMILY_GLYPHS = {
    "playstation": {"A": "✕", "B": "○", "X": "□", "Y": "△", "LB": "L1", "RB": "R1", "LT": "L2", "RT": "R2",
                    "HOME": "PS"},
    "nintendo": {"A": "B", "B": "A", "X": "Y", "Y": "X", "LB": "L", "RB": "R", "LT": "ZL", "RT": "ZR",
                 "HOME": "⌂", "SHARE": "Capture"},
    "xbox": {"HOME": "Ⓧ"},
}


# ---- each family's own outline and layout ---------------------------------------------------
# Drawn in the same plain style as the SCUF, from where each family's controls sit; no
# makers' logos. Buff's names are positions (A is the bottom face button on every pad).

@dataclass
class Shape:
    body: str                                   # which outline (see ControllerView._body)
    face: dict                                  # "A".."Y" -> centre
    sticks: dict                                # "LS"/"RS" -> centre
    dpad: tuple
    bumpers: dict
    triggers: dict
    pills: dict                                 # "VIEW"/"MENU" -> (centre, tilt)
    pill_style: str = "pill"                    # pill (SCUF), round (Xbox), slim (PS), sign (Switch)
    home: tuple = ((505, 330), 22)
    share: tuple | None = None                  # Share / Capture on the front: centre
    touchpad: QRectF | None = None              # PlayStation's
    scuf: bool = False                          # the light panel, Player button and G keys
    dpad_well: float = 60                       # the round dish round the d-pad (0: none)
    dpad_spread: float = 0                      # PlayStation's four separate arrows
    face_well: float = 0                        # a dish round the face buttons (PlayStation)


def _xboxlike_face(x: float, y: float, gap: float = 46) -> dict:
    return {"Y": (x, y), "X": (x - gap, y + gap), "B": (x + gap, y + gap), "A": (x, y + 2 * gap)}


SHAPES = {
    "scuf": Shape("scuf", FACE, STICKS, DPAD, BUMPERS, TRIGGERS, PILLS, "pill",
                  ROUND["HOME"][:2], scuf=True),
    "xbox": Shape("xbox", _xboxlike_face(702, 196), {"LS": (318, 248), "RS": (596, 366)},
                  (404, 366),
                  {"LB": QRectF(185, 86, 200, 28), "RB": QRectF(615, 86, 200, 28)},
                  {"LT": QRectF(212, 22, 140, 54), "RT": QRectF(648, 22, 140, 54)},
                  {"VIEW": ((440, 250), 0), "MENU": ((560, 250), 0)}, "round",
                  ((500, 172), 26), share=(500, 286)),
    "playstation": Shape("playstation", _xboxlike_face(740, 180, 54), {"LS": (385, 364), "RS": (615, 364)},
                         (265, 235),
                         {"LB": QRectF(170, 82, 190, 26), "RB": QRectF(640, 82, 190, 26)},
                         {"LT": QRectF(200, 18, 130, 54), "RT": QRectF(670, 18, 130, 54)},
                         {"VIEW": ((350, 168), -14), "MENU": ((650, 168), 14)}, "slim",
                         ((500, 340), 19), touchpad=QRectF(385, 126, 230, 132),
                         dpad_well=82, dpad_spread=10, face_well=90),
    "nintendo": Shape("nintendo", _xboxlike_face(700, 192), {"LS": (318, 240), "RS": (596, 362)},
                      (404, 362),
                      {"LB": QRectF(185, 86, 200, 28), "RB": QRectF(615, 86, 200, 28)},
                      {"LT": QRectF(212, 22, 140, 54), "RT": QRectF(648, 22, 140, 54)},
                      {"VIEW": ((430, 176), 0), "MENU": ((570, 176), 0)}, "sign",
                      ((556, 252), 17), share=(444, 252), dpad_well=0),
}
SHAPES["other"] = SHAPES["xbox"]  # 8BitDo and most others are laid out as an Xbox pad


def _grip(cx: float, cy: float, w: float, h: float, tilt: float) -> QPainterPath:
    """A handle: an upright ellipse, tilted outwards."""
    e = QPainterPath()
    e.addEllipse(QRectF(-w / 2, -h / 2, w, h))
    t = QTransform()
    t.translate(cx, cy)
    t.rotate(tilt)
    return t.map(e)


def _rounded(r: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(r, radius, radius)
    return path


def body_path(kind: str) -> QPainterPath:
    """The controller's outline, seen from the front."""
    if kind == "xbox":
        main = _rounded(QRectF(150, 118, 700, 300), 105)
        main = main.united(_rounded(QRectF(300, 290, 400, 165), 75))
        top = QPainterPath()
        top.addEllipse(QRectF(392, 104, 216, 130))  # the rise round the Guide button
        main = main.united(top)
        for cx, tilt in ((262, 16), (738, -16)):
            main = main.united(_grip(cx, 410, 252, 352, tilt))
        return main
    if kind == "playstation":
        main = _rounded(QRectF(128, 108, 744, 268), 84)
        main = main.united(_rounded(QRectF(300, 296, 400, 158), 64))
        for cx, tilt in ((240, 21), (760, -21)):
            main = main.united(_grip(cx, 418, 232, 360, tilt))
        return main
    if kind == "nintendo":
        main = _rounded(QRectF(146, 114, 708, 300), 110)
        main = main.united(_rounded(QRectF(300, 290, 400, 160), 76))
        for cx, tilt in ((258, 11), (742, -11)):
            main = main.united(_grip(cx, 412, 258, 350, tilt))
        return main
    main = QPainterPath()  # the SCUF Envision Pro
    main.addRoundedRect(QRectF(130, 104, 740, 372), 130, 130)
    for x in (112, 638):
        grip = QPainterPath()
        grip.addEllipse(QRectF(x, 250, 250, 340))
        main = main.united(grip)
    return main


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
        STICK_RING=QColor(T.look.ring),
    )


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
        self.labels: dict[str, str] = {}  # e.g. A -> ✕ on a PlayStation pad
        # the buttons this controller has (None: a SCUF, draw them all); another make's pad
        # gets no light panel, G keys or Player button, and only the extras it has
        self.only: set[str] | None = None
        self.family: str | None = None  # whose outline to draw (see SHAPES); None: the SCUF
        self.locked: set[str] = set()  # buttons it has that Buff can't read yet: drawn dimmed
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(33)

    @property
    def shape(self) -> Shape:
        return SHAPES.get(self.family or "scuf", SHAPES["scuf"])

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
        refresh_colours()
        sh = SHAPES["scuf"] if self.back else self.shape  # (the back view is the SCUF's)
        self._body(p, sh.body)
        if self.back:
            self._back(p)
            p.end()
            return
        for cid, r in sh.triggers.items():
            self._trigger(p, cid, r)
        for cid, r in sh.bumpers.items():
            self._rect(p, cid, r, 15, cid)
        if sh.touchpad is not None:
            self._touchpad(p, sh.touchpad)
        if sh.face_well:
            fx, fy = sh.face["Y"][0], (sh.face["Y"][1] + sh.face["A"][1]) / 2
            p.setPen(QPen(RECESS, 3))
            p.setBrush(WELL)
            p.drawEllipse(QPointF(fx, fy), sh.face_well, sh.face_well)
        for cid, (x, y) in sh.face.items():
            self._circle(p, cid, x, y, 25, cid, LETTER, FACE_FILL)
        for cid, ((x, y), tilt) in sh.pills.items():
            self._pill(p, cid, x, y, tilt, sh.pill_style)
        (hx, hy), hr = sh.home
        self._circle(p, "HOME", hx, hy, hr, "", LABEL)
        if sh.share is not None and (self.only is None or "SHARE" in self.only):
            self._share(p, sh)
        for cid, (x, y) in sh.sticks.items():
            self._stick(p, cid, x, y)
        self._dpad(p, sh.dpad, sh.dpad_well, sh.dpad_spread)
        self._front_extras(p)
        if self.back_row:
            self._back_row(p)
        else:
            self._extras(p)
        p.end()

    def _front_extras(self, p: QPainter) -> None:
        """The light panel, the Player button and the G1-G5 strip."""
        if not self.shape.scuf or self.only is not None:  # another make: its home button's name
            (x, y), r = self.shape.home
            home = self.labels.get("HOME", "⌂")
            self._label(p, QRectF(x - r, y - r, 2 * r, 2 * r), home, LABEL, "HOME",
                        16 if len(home) == 1 else 10)
            return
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
        if self.only is not None:
            row = [(c, l) for c, l in BACK_ROW if c in self.only] + \
                  ([("SHARE", "Share")] if "SHARE" in self.only and self.shape.share is None else [])
            if not row:
                return
        f = QFont()
        f.setPointSizeF(12)
        p.setFont(f)
        p.setPen(TEXT)
        p.drawText(QRectF(0, 594, W, 24), Qt.AlignmentFlag.AlignCenter,
                   "Sides and back paddles, as you hold it" if self.only is None else "Extra buttons")
        x0 = (W - len(row) * (width + gap) + gap) / 2
        for i, (cid, label) in enumerate(row):
            if not cid:
                continue
            r = QRectF(x0 + i * (width + gap), 626, width, 44)
            self._style(p, cid)
            p.drawRoundedRect(r, 14 if label.startswith("S") else 22, 22)
            self._label(p, r, self.labels.get(cid, label), LABEL, cid, 13)

    def _glow(self) -> QColor:
        c = QColor(ACCENT)
        c.setAlphaF(0.55 + 0.45 * math.sin(self._phase))
        return c

    def _style(self, p: QPainter, cid: str, fill: QColor | None = None) -> None:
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
        if text == cid:  # a control's own name: as this make of controller prints it
            text = self.labels.get(cid, text)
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
        main = body_path(kind)
        g = QLinearGradient(0, 104, 0, 590)
        g.setColorAt(0, BODY_TOP)
        g.setColorAt(1, BODY_BOTTOM)
        p.setBrush(QBrush(g))
        p.setPen(QPen(BODY_EDGE, 3))
        p.drawPath(main)

    def _rect(self, p, cid, r: QRectF, radius, label) -> None:
        self._style(p, cid)
        p.drawRoundedRect(r, radius, radius)
        self._label(p, r, label, LABEL, cid, 11)

    def _pill(self, p, cid, x, y, tilt, style: str = "pill") -> None:
        p.save()
        p.translate(x, y)
        p.rotate(tilt)
        self._style(p, cid, FACE_FILL)
        ink = self._ink(cid)
        if style == "slim":  # PlayStation: slim slanted buttons, their names beside them
            p.drawRoundedRect(QRectF(-7, -15, 14, 30), 7, 7)
            p.restore()
            words = {"VIEW": "SHARE", "MENU": "OPTIONS"}
            words = {**words, **{k: v.upper() for k, v in self.labels.items() if k in words and len(v) < 9}}
            f = QFont()
            f.setPointSizeF(7.5)
            p.setFont(f)
            p.setPen(ink)
            p.drawText(QRectF(x - 45, y - 42, 90, 16), Qt.AlignmentFlag.AlignCenter, words[cid])
            return
        if style == "sign":  # Switch: small round − and + buttons
            p.drawEllipse(QPointF(0, 0), 15, 15)
            p.setPen(QPen(ink, 3))
            p.drawLine(QPointF(-6, 0), QPointF(6, 0))
            if cid == "MENU":
                p.drawLine(QPointF(0, -6), QPointF(0, 6))
            p.restore()
            return
        if style == "round":  # Xbox: small round buttons with the same marks
            p.drawEllipse(QPointF(0, 0), 15, 15)
        else:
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

    def _touchpad(self, p, r: QRectF) -> None:
        """PlayStation's touchpad, with the light strip along its top edge."""
        p.setPen(QPen(PART_EDGE, 2))
        p.setBrush(GRILLE)
        p.drawRoundedRect(r, 16, 16)
        third = r.width() / 3  # its click: left, middle or right, by where the finger is
        for i, cid in enumerate(("TOUCH_L", "TOUCH_C", "TOUCH_R")):
            zone = QRectF(r.left() + i * third, r.top(), third, r.height()).adjusted(5, 5, -5, -5)
            if cid in self.pressed or cid == self.target or cid == self.flash:
                self._style(p, cid)
                p.drawRoundedRect(zone, 12, 12)
            if i:
                p.setPen(QPen(PART_EDGE, 1, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(zone.left() - 5, r.top() + 14), QPointF(zone.left() - 5, r.bottom() - 14))
        strip = QRectF(r.left() + 18, r.top() - 11, r.width() - 36, 7)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self.light) if self.light else PART_EDGE)
        p.drawRoundedRect(strip, 3.5, 3.5)

    def _share(self, p, sh: Shape) -> None:
        """Share (Xbox Series: a small pill under the Guide button) or Capture (Switch: a
        small rounded square)."""
        x, y = sh.share
        self._style(p, "SHARE", FACE_FILL)
        if "SHARE" in self.locked:  # there, but Buff can't read it yet: dashed, never lit
            p.setPen(QPen(PART_EDGE, 1.5, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
        if sh.body == "nintendo":
            p.drawRoundedRect(QRectF(x - 13, y - 13, 26, 26), 5, 5)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self._ink("SHARE"))
            p.drawEllipse(QPointF(x, y), 5, 5)  # its dot
        else:
            p.drawRoundedRect(QRectF(x - 15, y - 8, 30, 16), 8, 8)

    def _circle(self, p, cid, x, y, rad, label, colour, fill: QColor | None = None) -> None:
        self._style(p, cid, fill)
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
        if self.out_triggers is not None:  # what the game gets: a line across
            out = self.out_triggers.get(cid, 0.0)
            yline = r.bottom() - 4 - (r.height() - 8) * out
            p.setPen(QPen(TEXT, 3))
            p.drawLine(QPointF(r.left() - 8, yline), QPointF(r.right() + 8, yline))
        self._label(p, r, cid, LABEL, cid, 12)

    def _stick(self, p, cid, x, y) -> None:
        self._style(p, cid, STICK_BASE)
        p.drawEllipse(QPointF(x, y), STICK_R, STICK_R)
        p.setPen(QPen(STICK_RING, 4))  # the orange ring round each stick
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(x, y), STICK_R - 12, STICK_R - 12)
        dx, dy = self.sticks.get(cid, (0.0, 0.0))
        cap = QPointF(x + dx * STICK_R * 0.55, y + dy * STICK_R * 0.55)
        p.setPen(QPen(PART_EDGE, 2))
        p.setBrush(PRESSED if cid in self.pressed else STICK_CAP)
        p.drawEllipse(cap, 30, 30)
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

    def _dpad(self, p, centre: tuple = DPAD, well: float = 60, spread: float = 0) -> None:
        cx, cy = centre
        if well:
            p.setPen(QPen(RECESS, 3))  # the round recess the d-pad sits in
            p.setBrush(WELL)
            p.drawEllipse(QPointF(cx, cy), well, well)
        for cid, (ax, ay) in DPAD_ARMS.items():
            cx, cy = centre[0] + ax * spread, centre[1] + ay * spread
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
                self._label(p, r, label, LABEL, cid, 11)
