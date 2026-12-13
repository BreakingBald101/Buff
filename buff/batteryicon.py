"""The battery icon, for the app's top bar and the tray: filled to the level, with a
mark for what it's doing. Charging: a lightning bolt. Full: a tick. Draining: the fill
alone, green, yellow or red by level. A charging problem: red, with an exclamation mark.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap, QPolygonF

from buff import battery

GREEN, YELLOW, RED, GREY, BLUE = "#66bb6a", "#f2c94c", "#eb5757", "#8b949e", "#56ccf2"


def colour(level: int | None, state: str, connected: bool) -> str:
    if not connected or level is None:
        return GREY
    if state == battery.PROBLEM:
        return RED
    if state in (battery.CHARGING, battery.FULL):
        return GREEN if state == battery.FULL else BLUE
    return GREEN if level > 30 else YELLOW if level > 15 else RED


def pixmap(level: int | None, state: str, connected: bool, size: int = 64) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / 64, size / 64)
    c = QColor(colour(level, state, connected))
    p.setPen(QPen(c, 4))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(4, 16, 50, 32), 6, 6)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(c)
    p.drawRoundedRect(QRectF(55, 26, 6, 12), 2, 2)  # the nub
    if connected and level is not None:
        fill = 100 if state == battery.FULL else max(level, 4)
        p.drawRoundedRect(QRectF(9, 21, 40 * fill / 100, 22), 3, 3)
    mark = QColor("#ffffff")
    outline = QPen(QColor("#202020"), 2.5)
    if connected and state == battery.CHARGING:
        p.setPen(outline)
        p.setBrush(mark)
        p.drawPolygon(QPolygonF([QPointF(32, 10), QPointF(18, 34), QPointF(29, 34),
                                 QPointF(24, 54), QPointF(40, 28), QPointF(29, 28)]))
    elif connected and state == battery.FULL:
        p.setPen(QPen(QColor("#202020"), 9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawPolyline(QPolygonF([QPointF(19, 32), QPointF(27, 40), QPointF(40, 24)]))
        p.setPen(QPen(mark, 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawPolyline(QPolygonF([QPointF(19, 32), QPointF(27, 40), QPointF(40, 24)]))
    elif connected and state == battery.PROBLEM:
        f = QFont()
        f.setBold(True)
        f.setPixelSize(30)
        p.setFont(f)
        p.setPen(QPen(mark))
        p.drawText(QRectF(4, 16, 50, 32), Qt.AlignmentFlag.AlignCenter, "!")
    p.end()
    return pm


def state_of(entry: dict) -> tuple[str, str]:
    """(state, sentence) from one controller's entry in the driver's status note."""
    power = entry.get("power")
    if power:
        return power[0], power[1]
    code = entry.get("charging")  # from a driver older than the charge watch
    if code == 1:
        return battery.CHARGING, "Charging."
    if code == 3:
        return battery.FULL, "Fully charged."
    return (battery.DRAINING, "On battery.") if entry.get("battery") is not None else (battery.UNKNOWN, "")


def signal_pixmap(bars: int | None, size: int = 64) -> QPixmap:
    """Three rising bars, lit to the connection's quality: green, yellow or red."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / 64, size / 64)
    lit = QColor({3: GREEN, 2: YELLOW, 1: RED}.get(bars or 0, GREY))
    dim = QColor(GREY)
    dim.setAlpha(90)
    p.setPen(Qt.PenStyle.NoPen)
    for i in range(3):
        h = 16 + i * 14
        p.setBrush(lit if bars and i < bars else dim)
        p.drawRoundedRect(QRectF(8 + i * 18, 56 - h, 12, h), 3, 3)
    p.end()
    return pm
