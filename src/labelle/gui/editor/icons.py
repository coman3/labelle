"""Small vector icons drawn with QPainter, tinted to match the theme."""

from __future__ import annotations

from collections.abc import Callable
from functools import cache

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap

from labelle.gui.editor import theme

SIZE = 64  # drawn on a 64x64 grid, scaled by Qt as needed

Painter = Callable[[QPainter], None]
_ICONS: dict[str, Painter] = {}


def _icon(name: str) -> Callable[[Painter], Painter]:
    def register(fn: Painter) -> Painter:
        _ICONS[name] = fn
        return fn

    return register


def _pen(p: QPainter, width: float = 5.0) -> None:
    pen = QPen(p.brush().color(), width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)


@_icon("text")
def _text(p: QPainter) -> None:
    font = QFont("Sans Serif")
    font.setPixelSize(52)
    font.setBold(True)
    p.setFont(font)
    p.setPen(p.brush().color())
    p.drawText(QRectF(0, 0, SIZE, SIZE), Qt.AlignmentFlag.AlignCenter, "T")


@_icon("qr")
def _qr(p: QPainter) -> None:
    color = p.brush().color()
    p.setPen(Qt.PenStyle.NoPen)
    for x, y in ((6, 6), (38, 6), (6, 38)):
        p.setBrush(color)
        p.drawRoundedRect(QRectF(x, y, 20, 20), 3, 3)
        p.setBrush(QColor(0, 0, 0, 0))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        p.drawRect(QRectF(x + 4, y + 4, 12, 12))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.setBrush(color)
        p.drawRect(QRectF(x + 7, y + 7, 6, 6))
    p.setBrush(color)
    for x, y in ((40, 40), (50, 40), (40, 50), (52, 52), (30, 30), (30, 44), (44, 30)):
        p.drawRect(QRectF(x, y, 7, 7))


@_icon("barcode")
def _barcode(p: QPainter) -> None:
    color = p.brush().color()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    x = 8.0
    for w in (3, 6, 2, 3, 7, 2, 4, 3, 6, 2, 3):
        p.drawRect(QRectF(x, 10, w, 44))
        x += w + 2.2


@_icon("image")
def _image(p: QPainter) -> None:
    _pen(p)
    p.drawRoundedRect(QRectF(7, 11, 50, 42), 6, 6)
    path = QPainterPath(QPointF(10, 48))
    path.lineTo(26, 30)
    path.lineTo(36, 40)
    path.lineTo(42, 34)
    path.lineTo(54, 48)
    p.drawPath(path)
    p.drawEllipse(QPointF(44, 23), 4, 4)


@_icon("rectangle")
def _rect(p: QPainter) -> None:
    _pen(p)
    p.drawRoundedRect(QRectF(9, 14, 46, 36), 4, 4)


@_icon("ellipse")
def _ellipse(p: QPainter) -> None:
    _pen(p)
    p.drawEllipse(QRectF(8, 14, 48, 36))


@_icon("line")
def _line(p: QPainter) -> None:
    _pen(p, 6)
    p.drawLine(QPointF(10, 32), QPointF(54, 32))


@_icon("new")
def _new(p: QPainter) -> None:
    _pen(p)
    path = QPainterPath(QPointF(16, 8))
    path.lineTo(38, 8)
    path.lineTo(50, 20)
    path.lineTo(50, 56)
    path.lineTo(16, 56)
    path.closeSubpath()
    p.drawPath(path)
    p.drawLine(QPointF(33, 28), QPointF(33, 46))
    p.drawLine(QPointF(24, 37), QPointF(42, 37))


@_icon("open")
def _open(p: QPainter) -> None:
    _pen(p)
    path = QPainterPath(QPointF(8, 50))
    path.lineTo(8, 14)
    path.lineTo(24, 14)
    path.lineTo(30, 20)
    path.lineTo(52, 20)
    path.lineTo(52, 28)
    p.drawPath(path)
    path = QPainterPath(QPointF(8, 50))
    path.lineTo(16, 30)
    path.lineTo(58, 30)
    path.lineTo(50, 50)
    path.closeSubpath()
    p.drawPath(path)


@_icon("save")
def _save(p: QPainter) -> None:
    _pen(p)
    path = QPainterPath(QPointF(10, 10))
    path.lineTo(44, 10)
    path.lineTo(54, 20)
    path.lineTo(54, 54)
    path.lineTo(10, 54)
    path.closeSubpath()
    p.drawPath(path)
    p.drawRect(QRectF(20, 10, 20, 12))
    p.drawRect(QRectF(19, 34, 26, 20))


@_icon("undo")
def _undo(p: QPainter) -> None:
    _pen(p)
    path = QPainterPath(QPointF(14, 26))
    path.cubicTo(24, 12, 50, 14, 50, 34)
    path.cubicTo(50, 46, 40, 52, 30, 52)
    p.drawPath(path)
    p.drawLine(QPointF(14, 26), QPointF(14, 12))
    p.drawLine(QPointF(14, 26), QPointF(28, 28))


@_icon("redo")
def _redo(p: QPainter) -> None:
    p.translate(SIZE, 0)
    p.scale(-1, 1)
    _undo(p)


@_icon("zoom-in")
def _zoom_in(p: QPainter) -> None:
    _pen(p)
    p.drawEllipse(QPointF(27, 27), 17, 17)
    p.drawLine(QPointF(40, 40), QPointF(54, 54))
    p.drawLine(QPointF(19, 27), QPointF(35, 27))
    p.drawLine(QPointF(27, 19), QPointF(27, 35))


@_icon("zoom-out")
def _zoom_out(p: QPainter) -> None:
    _pen(p)
    p.drawEllipse(QPointF(27, 27), 17, 17)
    p.drawLine(QPointF(40, 40), QPointF(54, 54))
    p.drawLine(QPointF(19, 27), QPointF(35, 27))


@_icon("fit")
def _fit(p: QPainter) -> None:
    _pen(p)
    for sx, sy in ((1, 1), (-1, 1), (1, -1), (-1, -1)):
        cx, cy = 32 - sx * 22, 32 - sy * 22
        p.drawLine(QPointF(cx, cy), QPointF(cx + sx * 12, cy))
        p.drawLine(QPointF(cx, cy), QPointF(cx, cy + sy * 12))
    p.drawRoundedRect(QRectF(22, 24, 20, 16), 2, 2)


@_icon("grid")
def _grid(p: QPainter) -> None:
    _pen(p, 4)
    for v in (10, 27, 44):
        for w in (10, 27, 44):
            p.drawRoundedRect(QRectF(v, w, 11, 11), 2, 2)


@_icon("snap")
def _snap(p: QPainter) -> None:
    _pen(p, 6)
    path = QPainterPath(QPointF(16, 10))
    path.lineTo(16, 34)
    path.cubicTo(16, 58, 48, 58, 48, 34)
    path.lineTo(48, 10)
    p.drawPath(path)
    p.drawLine(QPointF(10, 18), QPointF(22, 18))
    p.drawLine(QPointF(42, 18), QPointF(54, 18))


@_icon("print")
def _print(p: QPainter) -> None:
    _pen(p)
    p.drawRect(QRectF(18, 8, 28, 14))
    p.drawRoundedRect(QRectF(8, 22, 48, 22), 5, 5)
    p.drawRect(QRectF(18, 36, 28, 20))
    p.drawLine(QPointF(24, 44), QPointF(40, 44))
    p.drawLine(QPointF(24, 50), QPointF(36, 50))


@_icon("delete")
def _delete(p: QPainter) -> None:
    _pen(p)
    p.drawLine(QPointF(10, 16), QPointF(54, 16))
    p.drawLine(QPointF(26, 16), QPointF(28, 8))
    p.drawLine(QPointF(28, 8), QPointF(36, 8))
    p.drawLine(QPointF(36, 8), QPointF(38, 16))
    path = QPainterPath(QPointF(16, 16))
    path.lineTo(20, 56)
    path.lineTo(44, 56)
    path.lineTo(48, 16)
    p.drawPath(path)


@_icon("duplicate")
def _duplicate(p: QPainter) -> None:
    _pen(p)
    p.drawRoundedRect(QRectF(8, 8, 32, 32), 5, 5)
    p.drawRoundedRect(QRectF(24, 24, 32, 32), 5, 5)


@_icon("front")
def _front(p: QPainter) -> None:
    _pen(p, 4)
    p.drawRoundedRect(QRectF(8, 26, 30, 30), 4, 4)
    p.setBrush(p.pen().color())
    p.drawRoundedRect(QRectF(24, 8, 32, 32), 4, 4)


@_icon("back")
def _back(p: QPainter) -> None:
    color = p.brush().color()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    p.drawRoundedRect(QRectF(8, 26, 30, 30), 4, 4)
    _pen(p, 4)
    p.setBrush(QColor(theme.current().surface))
    p.drawRoundedRect(QRectF(24, 8, 32, 32), 4, 4)


@_icon("cut")
def _cut(p: QPainter) -> None:
    _pen(p)
    p.drawEllipse(QPointF(18, 46), 8, 8)
    p.drawEllipse(QPointF(46, 46), 8, 8)
    p.drawLine(QPointF(24, 40), QPointF(48, 8))
    p.drawLine(QPointF(40, 40), QPointF(16, 8))


@_icon("template")
def _template(p: QPainter) -> None:
    _pen(p)
    p.drawRoundedRect(QRectF(8, 8, 48, 48), 6, 6)
    p.drawLine(QPointF(8, 24), QPointF(56, 24))
    p.drawLine(QPointF(26, 24), QPointF(26, 56))


@_icon("export")
def _export(p: QPainter) -> None:
    _pen(p)
    p.drawLine(QPointF(32, 8), QPointF(32, 40))
    p.drawLine(QPointF(32, 8), QPointF(22, 18))
    p.drawLine(QPointF(32, 8), QPointF(42, 18))
    path = QPainterPath(QPointF(10, 34))
    path.lineTo(10, 54)
    path.lineTo(54, 54)
    path.lineTo(54, 34)
    p.drawPath(path)


@_icon("refresh")
def _refresh(p: QPainter) -> None:
    _pen(p)
    p.drawArc(QRectF(12, 12, 40, 40), 30 * 16, 280 * 16)
    p.drawLine(QPointF(49, 16), QPointF(50, 28))
    p.drawLine(QPointF(50, 28), QPointF(38, 26))


@cache
def _render(name: str, color: str) -> QIcon:
    pixmap = QPixmap(SIZE, SIZE)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor(color))
    _ICONS[name](painter)
    painter.end()
    return QIcon(pixmap)


def icon(name: str, color: str | None = None) -> QIcon:
    return _render(name, color or theme.current().text)


def names() -> list[str]:
    return sorted(_ICONS)
