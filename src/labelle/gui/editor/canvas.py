"""The WYSIWYG label canvas: page, elements, selection, snapping and guides.

Scene units are millimetres. Each element shows its actual 1-bit render at the
printer's resolution (drawn without smoothing), so zooming in shows exactly the
dots that will be printed.
"""

from __future__ import annotations

import base64
import dataclasses
import json
import math
from dataclasses import dataclass, field
from enum import Enum

from PIL import Image
from PyQt6.QtCore import (
    QBuffer,
    QIODevice,
    QLineF,
    QMimeData,
    QPointF,
    QRectF,
    Qt,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QFont,
    QImage,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QTransform,
    QWheelEvent,
)
from PyQt6.QtWidgets import (
    QApplication,
    QGraphicsItem,
    QGraphicsObject,
    QGraphicsScene,
    QGraphicsSceneContextMenuEvent,
    QGraphicsSceneMouseEvent,
    QGraphicsView,
    QMenu,
    QStyleOptionGraphicsItem,
    QWidget,
)

from labelle.gui.editor import theme
from labelle.gui.editor.model import EditorModel
from labelle.lib.devices.labeler import PageSetup
from labelle.lib.document import Element, ImageElement, TextElement, element_from_dict
from labelle.lib.document_render import ElementRenderError, render_element

MIME_ELEMENTS = "application/x-labelle-elements"
MIN_SIZE_MM = 0.5
HANDLE_PX = 9
SNAP_PX = 7
PAGE_MARGIN_MM = 40


class Handle(Enum):
    TOP_LEFT = (0, 0)
    TOP = (1, 0)
    TOP_RIGHT = (2, 0)
    RIGHT = (2, 1)
    BOTTOM_RIGHT = (2, 2)
    BOTTOM = (1, 2)
    BOTTOM_LEFT = (0, 2)
    LEFT = (0, 1)

    @property
    def cursor(self) -> Qt.CursorShape:
        if self in (Handle.TOP_LEFT, Handle.BOTTOM_RIGHT):
            return Qt.CursorShape.SizeFDiagCursor
        if self in (Handle.TOP_RIGHT, Handle.BOTTOM_LEFT):
            return Qt.CursorShape.SizeBDiagCursor
        if self in (Handle.TOP, Handle.BOTTOM):
            return Qt.CursorShape.SizeVerCursor
        return Qt.CursorShape.SizeHorCursor

    def point(self, rect: QRectF) -> QPointF:
        hx, hy = self.value
        return QPointF(
            rect.left() + rect.width() * hx / 2, rect.top() + rect.height() * hy / 2
        )


def bitmap_to_qimage(bitmap: Image.Image, opaque: bool) -> QImage:
    """Show 1-bit ink in the theme's ink color, on transparent or paper background."""
    t = theme.current()
    ink = QColor(t.ink)
    paper = QColor(t.paper)
    mask = bitmap.convert("L")
    rgba = Image.new(
        "RGBA",
        bitmap.size,
        (paper.red(), paper.green(), paper.blue(), 255 if opaque else 0),
    )
    rgba.paste((ink.red(), ink.green(), ink.blue(), 255), mask=mask)
    data = rgba.tobytes("raw", "RGBA")
    image = QImage(data, rgba.width, rgba.height, QImage.Format.Format_RGBA8888)
    return image.copy()  # detach from the Python buffer


@dataclass
class CanvasState:
    page: PageSetup
    grid_mm: float = 1.0
    show_grid: bool = True
    snap: bool = True
    guides: list[QLineF] = field(default_factory=list)


class ElementItem(QGraphicsObject):
    def __init__(self, scene: LabelScene, element_id: str) -> None:
        super().__init__()
        self._scene = scene
        self.element_id = element_id
        self._pixmap: QPixmap | None = None
        self._error: str | None = None
        self._size = QRectF()
        self._hover = False
        #: Uncommitted geometry while being resized
        self.live_element: Element | None = None
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setAcceptHoverEvents(True)
        self.refresh()

    # --- Model sync ---

    @property
    def element(self) -> Element:
        return self._scene.model.element(self.element_id)

    def refresh(self, live: Element | None = None) -> None:
        """Re-render from the model, or from a live (uncommitted) copy."""
        self.live_element = live
        element = live or self.element
        self.prepareGeometryChange()
        self._size = QRectF(0, 0, element.w_mm, element.h_mm)
        self.setPos(element.x_mm, element.y_mm)
        try:
            bitmap = render_element(element, self._scene.state.page.dpi)
            self._pixmap = QPixmap.fromImage(bitmap_to_qimage(bitmap, element.invert))
            self._error = None
        except ElementRenderError as e:
            self._pixmap = None
            self._error = str(e)
        self.setToolTip(self._error or element.summary)
        self.update()

    @property
    def error(self) -> str | None:
        return self._error

    # --- Painting ---

    def _handle_size(self) -> float:
        return HANDLE_PX / max(self._scene.view_scale(), 1e-6)

    def boundingRect(self) -> QRectF:
        pad = self._handle_size()
        return self._size.adjusted(-pad, -pad, pad, pad)

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        path.addRect(self._size)
        return path

    def paint(
        self,
        painter: QPainter | None,
        option: QStyleOptionGraphicsItem | None,
        widget: QWidget | None = None,
    ) -> None:
        assert painter is not None
        t = theme.current()
        scale = self._scene.view_scale()
        if self._pixmap is not None:
            painter.save()
            # Zoomed in (a dot covers a screen pixel or more): show the real dots.
            # Zoomed out: smooth, to avoid aliasing.
            dots_per_mm = self._scene.state.page.dpi / 25.4
            painter.setRenderHint(
                QPainter.RenderHint.SmoothPixmapTransform, scale < dots_per_mm
            )
            painter.drawPixmap(self._size, self._pixmap, QRectF(self._pixmap.rect()))
            painter.restore()
        else:
            painter.save()
            danger = QColor(t.danger)
            danger.setAlpha(40)
            painter.fillRect(self._size, QBrush(danger, Qt.BrushStyle.BDiagPattern))
            painter.setPen(QPen(QColor(t.danger), 1.5 / scale, Qt.PenStyle.DashLine))
            painter.drawRect(self._size)
            painter.restore()
        selected = self.isSelected()
        if selected or self._hover:
            color = QColor(t.selection)
            if not selected:
                color.setAlpha(120)
            pen = QPen(color, 1.5 / scale)
            if self.element.locked:
                pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(self._size)
        if (
            selected
            and not self.element.locked
            and self._scene.single_selected() is self
        ):
            h = self._handle_size()
            painter.setPen(QPen(QColor(t.selection), 1.5 / scale))
            painter.setBrush(QColor(t.surface))
            for handle in Handle:
                p = handle.point(self._size)
                painter.drawRoundedRect(
                    QRectF(p.x() - h / 2, p.y() - h / 2, h, h), h / 4, h / 4
                )

    def handle_at(self, scene_pos: QPointF) -> Handle | None:
        if self.element.locked:
            return None
        local = self.mapFromScene(scene_pos)
        h = self._handle_size()
        for handle in Handle:
            p = handle.point(self._size)
            if (
                abs(local.x() - p.x()) <= h * 0.75
                and abs(local.y() - p.y()) <= h * 0.75
            ):
                return handle
        return None

    def scene_rect(self) -> QRectF:
        return self.mapRectToScene(self._size)

    def hoverEnterEvent(self, event) -> None:
        self._hover = True
        self.update()

    def hoverLeaveEvent(self, event) -> None:
        self._hover = False
        self.update()


class _Drag:
    """State of an in-progress move or resize."""

    def __init__(
        self,
        start: QPointF,
        items: list[ElementItem],
        handle: Handle | None = None,
    ) -> None:
        self.start = start
        self.items = items
        self.handle = handle
        self.origins = {
            i.element_id: (
                i.element.x_mm,
                i.element.y_mm,
                i.element.w_mm,
                i.element.h_mm,
            )
            for i in items
        }
        self.moved = False


class LabelScene(QGraphicsScene):
    selection_ids_changed = pyqtSignal(list)
    cursor_moved = pyqtSignal(float, float)
    edit_requested = pyqtSignal(str)
    context_action = pyqtSignal(str)

    def __init__(self, model: EditorModel, state: CanvasState) -> None:
        super().__init__()
        self.model = model
        self.state = state
        self._items: dict[str, ElementItem] = {}
        self._drag: _Drag | None = None
        self._syncing = False
        model.structure_changed.connect(self.rebuild)
        model.document_replaced.connect(self.rebuild)
        model.elements_changed.connect(self._on_elements_changed)
        model.page_changed.connect(self._update_page)
        self.selectionChanged.connect(self._emit_selection)
        self.rebuild()

    # --- Geometry helpers ---

    def view_scale(self) -> float:
        views = self.views()
        return views[0].transform().m11() if views else 4.0

    def page_rect(self) -> QRectF:
        document = self.model.document
        return QRectF(0, 0, document.effective_width_mm(), document.height_mm)

    def _update_page(self) -> None:
        rect = self.page_rect().adjusted(
            -PAGE_MARGIN_MM, -PAGE_MARGIN_MM, PAGE_MARGIN_MM, PAGE_MARGIN_MM
        )
        # Leave room to the right for roll media that grows
        rect.setRight(rect.right() + (200 if self.model.document.auto_length else 0))
        self.setSceneRect(rect)
        self.update()

    def set_page_setup(self, page: PageSetup) -> None:
        self.state.page = page
        for item in self._items.values():
            item.refresh()
        self._update_page()

    # --- Items ---

    def element_items(self) -> list[ElementItem]:
        return list(self._items.values())

    def item_for(self, element_id: str) -> ElementItem | None:
        return self._items.get(element_id)

    def rebuild(self) -> None:
        selected = set(self.selected_ids())
        self._syncing = True
        try:
            for item in self._items.values():
                self.removeItem(item)
            self._items = {}
            for z, element in enumerate(self.model.document.elements):
                item = ElementItem(self, element.id)
                item.setZValue(z)
                self.addItem(item)
                self._items[element.id] = item
                item.setSelected(element.id in selected)
        finally:
            self._syncing = False
        self._update_page()
        self._emit_selection()

    def _on_elements_changed(self, ids: list[str]) -> None:
        for element_id in ids:
            item = self._items.get(element_id)
            if item is not None:
                item.refresh()
        if self.model.document.auto_length:
            self._update_page()

    def errors(self) -> dict[str, str]:
        return {i: item.error for i, item in self._items.items() if item.error}

    # --- Selection ---

    def selected_items_ordered(self) -> list[ElementItem]:
        selected = [i for i in self.selectedItems() if isinstance(i, ElementItem)]
        order = {eid: n for n, eid in enumerate(self.model.ids)}
        return sorted(selected, key=lambda i: order.get(i.element_id, 0))

    def selected_ids(self) -> list[str]:
        return [i.element_id for i in self.selected_items_ordered()]

    def single_selected(self) -> ElementItem | None:
        items = self.selected_items_ordered()
        return items[0] if len(items) == 1 else None

    def select_ids(self, ids: list[str]) -> None:
        self._syncing = True
        try:
            self.clearSelection()
            for element_id in ids:
                item = self._items.get(element_id)
                if item is not None:
                    item.setSelected(True)
        finally:
            self._syncing = False
        self._emit_selection()

    def _emit_selection(self) -> None:
        if not self._syncing:
            self.selection_ids_changed.emit(self.selected_ids())
            for item in self._items.values():
                item.update()

    # --- Snapping ---

    def _snap_targets(self, exclude: set[str]) -> tuple[list[float], list[float]]:
        page = self.page_rect()
        xs = [page.left(), page.center().x()]
        ys = [page.top(), page.center().y(), page.bottom()]
        if not self.model.document.auto_length:
            xs.append(page.right())
        setup = self.state.page
        left, top, right, bottom = (setup.px_to_mm(v) for v in setup.safe_margin_px)
        if top:
            ys += [top, page.bottom() - bottom]
        if left and not self.model.document.auto_length:
            xs += [left, page.right() - right]
        for element_id, item in self._items.items():
            if element_id in exclude:
                continue
            r = item.scene_rect()
            xs += [r.left(), r.center().x(), r.right()]
            ys += [r.top(), r.center().y(), r.bottom()]
        return xs, ys

    def _best_snap(
        self, candidates: list[float], targets: list[float]
    ) -> tuple[float, float] | None:
        """Return (adjustment, target) for the closest candidate within reach."""
        reach = SNAP_PX / self.view_scale()
        best = None
        for c in candidates:
            for t in targets:
                d = t - c
                if abs(d) <= reach and (best is None or abs(d) < abs(best[0])):
                    best = (d, t)
        return best

    def _grid(self, value: float) -> float:
        g = self.state.grid_mm
        return round(value / g) * g if g > 0 else value

    def _snapping(self, event: QGraphicsSceneMouseEvent) -> bool:
        alt = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
        return self.state.snap and not alt

    def _snap_move(
        self, rect: QRectF, exclude: set[str], snap: bool
    ) -> tuple[float, float]:
        """Snap a moving rect; return the (dx, dy) correction and set guides."""
        self.state.guides = []
        if not snap:
            return 0.0, 0.0
        xs, ys = self._snap_targets(exclude)
        dx = dy = 0.0
        sx = self._best_snap([rect.left(), rect.center().x(), rect.right()], xs)
        if sx:
            dx = sx[0]
            self.state.guides.append(QLineF(sx[1], -1e4, sx[1], 1e4))
        else:
            dx = self._grid(rect.left()) - rect.left()
        sy = self._best_snap([rect.top(), rect.center().y(), rect.bottom()], ys)
        if sy:
            dy = sy[0]
            self.state.guides.append(QLineF(-1e4, sy[1], 1e4, sy[1]))
        else:
            dy = self._grid(rect.top()) - rect.top()
        return dx, dy

    def _snap_value(self, value: float, targets: list[float], vertical: bool) -> float:
        snap = self._best_snap([value], targets)
        if snap:
            t = snap[1]
            line = QLineF(t, -1e4, t, 1e4) if vertical else QLineF(-1e4, t, 1e4, t)
            self.state.guides.append(line)
            return t
        return self._grid(value)

    # --- Mouse interaction ---

    def _element_item_at(self, pos: QPointF) -> ElementItem | None:
        for item in self.items(pos):
            if isinstance(item, ElementItem) and item.shape().contains(
                item.mapFromScene(pos)
            ):
                return item
        return None

    def mousePressEvent(self, event: QGraphicsSceneMouseEvent | None) -> None:
        assert event is not None
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        pos = event.scenePos()
        single = self.single_selected()
        if single is not None:
            handle = single.handle_at(pos)
            if handle is not None:
                self._drag = _Drag(pos, [single], handle)
                event.accept()
                return
        item = self._element_item_at(pos)
        if item is None:
            if not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.clearSelection()
            super().mousePressEvent(event)  # lets the view rubber-band select
            return
        toggle = event.modifiers() & (
            Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier
        )
        if toggle:
            item.setSelected(not item.isSelected())
        elif not item.isSelected():
            self._syncing = True
            self.clearSelection()
            self._syncing = False
            item.setSelected(True)
        movable = [i for i in self.selected_items_ordered() if not i.element.locked]
        if movable and item.isSelected():
            self._drag = _Drag(pos, movable)
        event.accept()

    def mouseMoveEvent(self, event: QGraphicsSceneMouseEvent | None) -> None:
        assert event is not None
        pos = event.scenePos()
        self.cursor_moved.emit(pos.x(), pos.y())
        drag = self._drag
        if drag is None:
            self._update_hover_cursor(pos)
            super().mouseMoveEvent(event)
            return
        delta = pos - drag.start
        if not drag.moved:
            threshold = 3 / self.view_scale()
            if abs(delta.x()) < threshold and abs(delta.y()) < threshold:
                return
            drag.moved = True
        snap = self._snapping(event)
        if drag.handle is None:
            self._drag_move(drag, delta, snap)
        else:
            keep_aspect = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self._drag_resize(drag, pos, snap, keep_aspect)
        self.update()

    def _drag_move(self, drag: _Drag, delta: QPointF, snap: bool) -> None:
        union = QRectF()
        for item in drag.items:
            x, y, w, h = drag.origins[item.element_id]
            union = union.united(QRectF(x + delta.x(), y + delta.y(), w, h))
        dx, dy = self._snap_move(union, {i.element_id for i in drag.items}, snap)
        for item in drag.items:
            x, y, _, _ = drag.origins[item.element_id]
            item.setPos(x + delta.x() + dx, y + delta.y() + dy)

    def _drag_resize(
        self, drag: _Drag, pos: QPointF, snap: bool, keep_aspect: bool
    ) -> None:
        item = drag.items[0]
        assert drag.handle is not None
        x, y, w, h = drag.origins[item.element_id]
        left, top, right, bottom = x, y, x + w, y + h
        hx, hy = drag.handle.value
        self.state.guides = []
        xs, ys = self._snap_targets({item.element_id}) if snap else ([], [])
        px = self._snap_value(pos.x(), xs, True) if snap else pos.x()
        py = self._snap_value(pos.y(), ys, False) if snap else pos.y()
        if hx == 0:
            left = min(px, right - MIN_SIZE_MM)
        elif hx == 2:
            right = max(px, left + MIN_SIZE_MM)
        if hy == 0:
            top = min(py, bottom - MIN_SIZE_MM)
        elif hy == 2:
            bottom = max(py, top + MIN_SIZE_MM)
        if keep_aspect and hx != 1 and hy != 1 and w > 0 and h > 0:
            ratio = w / h
            new_w, new_h = right - left, bottom - top
            if new_w / ratio > new_h:
                new_h = new_w / ratio
            else:
                new_w = new_h * ratio
            if hx == 0:
                left = right - new_w
            else:
                right = left + new_w
            if hy == 0:
                top = bottom - new_h
            else:
                bottom = top + new_h
        live = dataclasses.replace(
            item.element,
            x_mm=left,
            y_mm=top,
            w_mm=right - left,
            h_mm=bottom - top,
        )
        item.refresh(live)

    def mouseReleaseEvent(self, event: QGraphicsSceneMouseEvent | None) -> None:
        assert event is not None
        drag = self._drag
        self._drag = None
        self.state.guides = []
        if drag is None:
            super().mouseReleaseEvent(event)
            return
        if drag.moved:
            updates = {}
            for item in drag.items:
                live = item.live_element
                if drag.handle is not None and live is not None:
                    values = {
                        "x_mm": round(live.x_mm, 3),
                        "y_mm": round(live.y_mm, 3),
                        "w_mm": round(live.w_mm, 3),
                        "h_mm": round(live.h_mm, 3),
                    }
                else:
                    pos = item.pos()
                    values = {"x_mm": round(pos.x(), 3), "y_mm": round(pos.y(), 3)}
                updates[item.element_id] = values
            self.model.change(updates, "Resize" if drag.handle else "Move")
            for item in drag.items:
                item.refresh()
        self.update()
        event.accept()

    def mouseDoubleClickEvent(self, event: QGraphicsSceneMouseEvent | None) -> None:
        assert event is not None
        item = self._element_item_at(event.scenePos())
        if item is not None:
            self.edit_requested.emit(item.element_id)
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def _update_hover_cursor(self, pos: QPointF) -> None:
        views = self.views()
        if not views:
            return
        single = self.single_selected()
        handle = single.handle_at(pos) if single is not None else None
        viewport = views[0].viewport()
        if viewport is None:
            return
        if handle is not None:
            viewport.setCursor(QCursor(handle.cursor))
        elif self._element_item_at(pos) is not None:
            viewport.setCursor(QCursor(Qt.CursorShape.SizeAllCursor))
        else:
            viewport.unsetCursor()

    def contextMenuEvent(self, event: QGraphicsSceneContextMenuEvent | None) -> None:
        assert event is not None
        item = self._element_item_at(event.scenePos())
        if item is not None and not item.isSelected():
            self.select_ids([item.element_id])
        menu = QMenu()
        has_selection = bool(self.selected_ids())
        entries = [
            ("Cut", "cut", QKeySequence.StandardKey.Cut, has_selection),
            ("Copy", "copy", QKeySequence.StandardKey.Copy, has_selection),
            ("Paste", "paste", QKeySequence.StandardKey.Paste, True),
            ("Duplicate", "duplicate", None, has_selection),
            None,
            ("Bring to front", "front", None, has_selection),
            ("Send to back", "back", None, has_selection),
            ("Lock / unlock", "lock", None, has_selection),
            None,
            ("Delete", "delete", QKeySequence.StandardKey.Delete, has_selection),
        ]
        for entry in entries:
            if entry is None:
                menu.addSeparator()
                continue
            label, action_name, shortcut, enabled = entry
            action = menu.addAction(label)
            assert action is not None
            if shortcut is not None:
                action.setShortcut(QKeySequence(shortcut))
            action.setEnabled(enabled)
            action.triggered.connect(
                lambda _=False, n=action_name: self.context_action.emit(n)
            )
        menu.exec(event.screenPos())

    # --- Background and guides ---

    def drawBackground(self, painter: QPainter | None, rect: QRectF) -> None:
        assert painter is not None
        t = theme.current()
        painter.fillRect(rect, QColor(t.canvas))
        page = self.page_rect()
        scale = self.view_scale()
        setup = self.state.page
        roll = self.model.document.auto_length or setup.is_roll
        radius = setup.px_to_mm(setup.corner_radius_px)
        # Soft drop shadow
        painter.setPen(Qt.PenStyle.NoPen)
        for i in range(6, 0, -1):
            shadow = QColor(0, 0, 0, 10 if not t.dark else 28)
            painter.setBrush(shadow)
            spread = i * 0.8 / max(scale / 4, 0.25)
            painter.drawRoundedRect(
                page.adjusted(-spread, -spread + 1.2, spread, spread + 1.2),
                radius + spread,
                radius + spread,
            )
        painter.setBrush(QColor(t.paper))
        if roll:
            painter.drawPolygon(self._torn_page(page))
        else:
            painter.drawRoundedRect(page, radius, radius)
        self._draw_grid(painter, page, scale)
        self._draw_safe_area(painter, page, scale)
        self._draw_feed_arrow(painter, page, scale, roll)

    def _torn_page(self, page: QRectF) -> QPolygonF:
        """Outline the page with zig-zagged ends, like a strip cut from a roll."""
        tooth = min(2.0, page.height() / 8)
        points = [QPointF(page.left(), page.top()), QPointF(page.right(), page.top())]
        n = max(2, int(page.height() / tooth))
        for i in range(1, n + 1):
            y = page.top() + page.height() * i / n
            points.append(QPointF(page.right() + (tooth * 0.6 if i % 2 else 0), y))
        points.append(QPointF(page.left(), page.bottom()))
        for i in range(n - 1, 0, -1):
            y = page.top() + page.height() * i / n
            points.append(QPointF(page.left() - (tooth * 0.6 if i % 2 else 0), y))
        return QPolygonF(points)

    def _draw_grid(self, painter: QPainter, page: QRectF, scale: float) -> None:
        if not self.state.show_grid or self.state.grid_mm <= 0:
            return
        step = self.state.grid_mm
        while step * scale < 8:
            step *= 5
        color = QColor(theme.current().text_muted)
        color.setAlpha(70)
        pen = QPen(color, 1.6 / scale)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        nx = int(page.width() / step)
        ny = int(page.height() / step)
        if nx * ny > 40000:
            return
        points = [
            QPointF(page.left() + i * step, page.top() + j * step)
            for i in range(1, nx + 1)
            for j in range(1, ny + 1)
        ]
        painter.drawPoints(points)

    def _draw_safe_area(self, painter: QPainter, page: QRectF, scale: float) -> None:
        setup = self.state.page
        left, top, right, bottom = (setup.px_to_mm(v) for v in setup.safe_margin_px)
        if not any((left, top, right, bottom)):
            return
        if self.model.document.auto_length:
            left = right = 0
        color = QColor(theme.current().accent)
        color.setAlpha(110)
        pen = QPen(color, 1 / scale, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(page.adjusted(left, top, -right, -bottom))

    def _draw_feed_arrow(
        self, painter: QPainter, page: QRectF, scale: float, roll: bool
    ) -> None:
        t = theme.current()
        color = QColor(t.text_muted)
        painter.setPen(QPen(color, 1.5 / scale))
        font = QFont()
        font.setPixelSize(12)
        painter.save()
        painter.translate(page.left(), page.bottom())
        painter.scale(1 / scale, 1 / scale)
        if self.state.page.feed_along_x:
            y = 18
            painter.drawLine(QPointF(0, y), QPointF(60, y))
            painter.drawLine(QPointF(0, y), QPointF(7, y - 5))
            painter.drawLine(QPointF(0, y), QPointF(7, y + 5))
            painter.setFont(font)
            text = "feed - this end prints first"
            if roll:
                text += "  ·  roll: length follows content"
            painter.drawText(QPointF(68, y + 4), text)
        else:
            painter.setFont(font)
            painter.drawText(QPointF(0, 22), "top edge prints first")
        painter.restore()
        painter.save()
        painter.translate(page.left(), page.top())
        painter.scale(1 / scale, 1 / scale)
        painter.setFont(font)
        width_mm = page.width()
        painter.drawText(
            QPointF(0, -8),
            f"{width_mm:.1f} x {page.height():.1f} mm  ·  "
            f"{self.state.page.description}",
        )
        painter.restore()

    def drawForeground(self, painter: QPainter | None, rect: QRectF) -> None:
        assert painter is not None
        if not self.state.guides:
            return
        pen = QPen(QColor(theme.current().guide), 1.2 / self.view_scale())
        painter.setPen(pen)
        for line in self.state.guides:
            painter.drawLine(line)

    # --- Clipboard ---

    def copy_selection(self) -> None:
        elements = [self.model.element(i).to_dict() for i in self.selected_ids()]
        if not elements:
            return
        mime = QMimeData()
        payload = json.dumps(elements)
        mime.setData(MIME_ELEMENTS, payload.encode())
        mime.setText(payload)
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setMimeData(mime)

    def paste(self) -> list[str]:
        clipboard = QApplication.clipboard()
        mime = clipboard.mimeData() if clipboard is not None else None
        if mime is None:
            return []
        if mime.hasFormat(MIME_ELEMENTS):
            data = json.loads(bytes(mime.data(MIME_ELEMENTS).data()).decode())
            elements = [element_from_dict(d).clone() for d in data]
            for element in elements:
                element.x_mm += 2
                element.y_mm += 2
        elif mime.hasImage():
            image = mime.imageData()
            elements = [self._image_element_from_qimage(image)]
        elif mime.hasText() and mime.text().strip():
            page = self.page_rect()
            elements = [
                TextElement(
                    x_mm=page.width() * 0.1,
                    y_mm=page.height() * 0.3,
                    w_mm=page.width() * 0.8,
                    h_mm=page.height() * 0.4,
                    text=mime.text().strip(),
                )
            ]
        else:
            return []
        self.model.add(elements, "Paste")
        ids = [e.id for e in elements]
        self.select_ids(ids)
        return ids

    def _image_element_from_qimage(self, image: QImage) -> ImageElement:
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        page = self.page_rect()
        aspect = image.width() / max(1, image.height())
        h = page.height() * 0.6
        return ImageElement(
            data_b64=base64.b64encode(bytes(buffer.data().data())).decode(),
            filename="pasted.png",
            x_mm=page.width() * 0.1,
            y_mm=page.height() * 0.2,
            w_mm=h * aspect,
            h_mm=h,
        )


class LabelView(QGraphicsView):
    zoom_changed = pyqtSignal(float)
    files_dropped = pyqtSignal(list, float, float)

    MIN_SCALE = 0.5  # px per mm
    MAX_SCALE = 80.0

    def __init__(self, scene: LabelScene, parent: QWidget | None = None) -> None:
        super().__init__(scene, parent)
        self._scene = scene
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setRubberBandSelectionMode(Qt.ItemSelectionMode.IntersectsItemShape)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self._panning: QPointF | None = None
        self.setTransform(QTransform.fromScale(4, 4))

    @property
    def scale_factor(self) -> float:
        return self.transform().m11()

    def set_scale(self, scale: float) -> None:
        scale = min(self.MAX_SCALE, max(self.MIN_SCALE, scale))
        self.setTransform(QTransform.fromScale(scale, scale))
        self.zoom_changed.emit(scale)
        for item in self._scene.element_items():
            item.prepareGeometryChange()

    def zoom_by(self, factor: float) -> None:
        self.set_scale(self.scale_factor * factor)

    def fit_page(self) -> None:
        page = self._scene.page_rect()
        margin = max(page.width(), page.height()) * 0.08 + 6
        target = page.adjusted(-margin, -margin, margin, margin + 6)
        viewport = self.viewport()
        if viewport is None or target.width() <= 0:
            return
        scale = min(
            viewport.width() / target.width(), viewport.height() / target.height()
        )
        self.set_scale(scale)
        self.centerOn(target.center())

    def wheelEvent(self, event: QWheelEvent | None) -> None:
        assert event is not None
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            steps = event.angleDelta().y() / 120
            self.zoom_by(math.pow(1.15, steps))
            event.accept()
        else:
            super().wheelEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.MiddleButton:
            self._panning = event.position()
            viewport = self.viewport()
            if viewport is not None:
                viewport.setCursor(QCursor(Qt.CursorShape.ClosedHandCursor))
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._panning is not None:
            delta = event.position() - self._panning
            self._panning = event.position()
            h, v = self.horizontalScrollBar(), self.verticalScrollBar()
            if h is not None and v is not None:
                h.setValue(h.value() - int(delta.x()))
                v.setValue(v.value() - int(delta.y()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.MiddleButton and self._panning is not None:
            self._panning = None
            viewport = self.viewport()
            if viewport is not None:
                viewport.unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:
        urls = event.mimeData().urls()
        paths = [u.toLocalFile() for u in urls if u.isLocalFile()]
        if paths:
            pos = self.mapToScene(event.position().toPoint())
            self.files_dropped.emit(paths, pos.x(), pos.y())
            event.acceptProposedAction()
        else:
            super().dropEvent(event)
