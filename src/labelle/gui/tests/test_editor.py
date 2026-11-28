"""Tests of the canvas editor. USB scanning is stubbed out: nothing is printed."""

from __future__ import annotations

import pytest
from PyQt6.QtCore import QPoint, QPointF, QSettings, Qt
from PyQt6.QtWidgets import QPlainTextEdit
from pytestqt.qtbot import QtBot

from labelle.gui.editor.canvas import ElementItem, Handle
from labelle.gui.editor.window import EditorWindow, TemplateDialog
from labelle.lib.devices.usb_device import UsbDevice
from labelle.lib.document import LabelDocument, QrElement, TextElement


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(UsbDevice, "supported_devices", staticmethod(set))
    QSettings.setPath(
        QSettings.Format.NativeFormat, QSettings.Scope.UserScope, str(tmp_path)
    )
    QSettings("labelle", "editor").clear()


@pytest.fixture
def window(qtbot: QtBot):
    w = EditorWindow()
    w.resize(1400, 900)
    w.show()
    qtbot.waitExposed(w)
    w.model.replace_document(LabelDocument(width_mm=152.4, height_mm=101.6))
    w._apply_page_setup()
    w.view.set_scale(4)
    w.view.centerOn(w.scene.page_rect().center())
    yield w
    # Skip the "save changes?" prompt when the window closes
    w.model.undo_stack.setClean()
    w.close()
    w.deleteLater()


def _view_point(window: EditorWindow, x_mm: float, y_mm: float) -> QPoint:
    return window.view.mapFromScene(QPointF(x_mm, y_mm))


def _drag(qtbot: QtBot, window: EditorWindow, start: QPoint, end: QPoint) -> None:
    viewport = window.view.viewport()
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    steps = 6
    for i in range(1, steps + 1):
        p = start + (end - start) * i / steps
        qtbot.mouseMove(viewport, pos=QPoint(round(p.x()), round(p.y())))
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)


def test_starts_offline_without_printer(window: EditorWindow):
    assert not window.printer.has_printer()
    assert not window._print_button.isEnabled()
    assert window.printer.labeler.page_setup().dpi == 203


def test_insert_select_and_undo(window: EditorWindow):
    window.insert("text")
    assert len(window.model.document.elements) == 1
    element = window.model.document.elements[0]
    assert isinstance(element, TextElement)
    assert window.scene.selected_ids() == [element.id]
    assert window.layers.count() == 1
    window.model.undo_stack.undo()
    assert window.model.document.elements == []
    window.model.undo_stack.redo()
    assert len(window.model.document.elements) == 1


def test_drag_moves_and_snaps_to_grid(qtbot: QtBot, window: EditorWindow):
    element = QrElement(x_mm=10, y_mm=10, w_mm=20, h_mm=20)
    window.model.add([element])
    start = _view_point(window, 20, 20)
    end = _view_point(window, 20 + 15.3, 20 + 7.6)
    _drag(qtbot, window, start, end)
    moved = window.model.element(element.id)
    # Moved by roughly the drag distance, then snapped to the 1 mm grid
    assert moved.x_mm == pytest.approx(25, abs=1.01)
    assert moved.y_mm == pytest.approx(18, abs=1.01)
    assert moved.x_mm == round(moved.x_mm)
    window.model.undo_stack.undo()
    assert window.model.element(element.id).x_mm == 10


def test_resize_with_handle(qtbot: QtBot, window: EditorWindow):
    element = TextElement(x_mm=10, y_mm=10, w_mm=40, h_mm=10, text="Resize me")
    window.model.add([element])
    window.scene.select_ids([element.id])
    item = window.scene.item_for(element.id)
    assert isinstance(item, ElementItem)
    corner = Handle.BOTTOM_RIGHT.point(item.scene_rect())
    start = window.view.mapFromScene(corner)
    end = _view_point(window, corner.x() + 20, corner.y() + 10)
    _drag(qtbot, window, start, end)
    resized = window.model.element(element.id)
    assert resized.x_mm == 10
    assert resized.w_mm == pytest.approx(60, abs=1.01)
    assert resized.h_mm == pytest.approx(20, abs=1.01)


def test_nudge_and_delete_keys(qtbot: QtBot, window: EditorWindow):
    element = TextElement(x_mm=10, y_mm=10)
    window.model.add([element])
    window.scene.select_ids([element.id])
    window.view.setFocus()
    qtbot.keyClick(window.view, Qt.Key.Key_Right)
    qtbot.keyClick(window.view, Qt.Key.Key_Down, Qt.KeyboardModifier.ShiftModifier)
    moved = window.model.element(element.id)
    assert (moved.x_mm, moved.y_mm) == (10.5, 15)
    qtbot.keyClick(window.view, Qt.Key.Key_Delete)
    assert window.model.document.elements == []


def test_properties_edit_text(qtbot: QtBot, window: EditorWindow):
    window.insert("text")
    element_id = window.model.ids[0]
    edit = window.properties._text_edit
    assert isinstance(edit, QPlainTextEdit)
    edit.setPlainText("Hello from the panel")

    def updated() -> bool:
        element = window.model.element(element_id)
        return (
            isinstance(element, TextElement) and element.text == "Hello from the panel"
        )

    qtbot.waitUntil(updated)


def test_copy_paste_and_duplicate(window: EditorWindow):
    element = QrElement(x_mm=10, y_mm=10)
    window.model.add([element])
    window.scene.select_ids([element.id])
    window.scene.copy_selection()
    pasted = window.scene.paste()
    assert len(pasted) == 1 and pasted[0] != element.id
    assert window.model.element(pasted[0]).x_mm == 12
    window.duplicate()
    assert len(window.model.document.elements) == 3


def test_align_to_label(window: EditorWindow):
    element = TextElement(x_mm=3, y_mm=3, w_mm=50, h_mm=10)
    window.model.add([element])
    window.scene.select_ids([element.id])
    window.on_arrange("align-hcenter")
    window.on_arrange("align-bottom")
    aligned = window.model.element(element.id)
    assert aligned.x_mm == pytest.approx((152.4 - 50) / 2)
    assert aligned.y_mm == pytest.approx(101.6 - 10)


def test_save_and_open(window: EditorWindow, tmp_path):
    window.insert("qr")
    path = tmp_path / "test.labelle.json"
    window._path = path
    assert window.save_document()
    assert window.model.undo_stack.isClean()
    window.model.replace_document(LabelDocument())
    window.open_document(str(path))
    assert len(window.model.document.elements) == 1
    assert isinstance(window.model.document.elements[0], QrElement)
    assert window.windowTitle().startswith("test.labelle.json")


def test_roll_media_makes_auto_length_page(window: EditorWindow):
    combo = window.printer._media
    combo.setCurrentIndex(combo.findText("Satin ribbon 25 mm"))
    document = window.model.document
    assert document.auto_length
    assert document.height_mm == pytest.approx(199 * 25.4 / 203, abs=0.01)
    window.insert("text")
    page, errors = window.render_page()
    assert errors == {}
    assert page.height == 199
    assert page.width == round(document.effective_width_mm() * 203 / 25.4)


def test_die_cut_render_matches_printer_dots(window: EditorWindow):
    window.insert("barcode")
    page, errors = window.render_page()
    assert errors == {}
    assert page.size == (1218, 812)


def test_template_dialog_builds_documents(window: EditorWindow):
    dialog = TemplateDialog(101.6, 152.4, False, window)
    for row in range(dialog._list.count()):
        dialog._list.setCurrentRow(row)
        document = dialog.selected()
        assert document is not None
        assert document.height_mm == 152.4
