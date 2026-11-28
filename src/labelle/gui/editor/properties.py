"""The properties panel: edits the selected elements, or the page."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from labelle.gui.editor import icons
from labelle.gui.editor.model import EditorModel
from labelle.lib.constants import BarcodeType
from labelle.lib.document import (
    BarcodeElement,
    Element,
    HAlign,
    ImageElement,
    QrElement,
    ShapeElement,
    ShapeKind,
    TextElement,
    VAlign,
)
from labelle.lib.font_config import FontStyle, get_available_fonts

IMAGE_FILTER = "Images (*.png *.jpg *.jpeg *.bmp *.gif *.webp *.tif *.tiff)"


def _spin(
    lo: float = -1000, hi: float = 3000, step: float = 0.5, suffix: str = " mm"
) -> QDoubleSpinBox:
    spin = QDoubleSpinBox()
    spin.setRange(lo, hi)
    spin.setDecimals(2)
    spin.setSingleStep(step)
    spin.setSuffix(suffix)
    spin.setKeyboardTracking(False)
    spin.setAccelerated(True)
    spin.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
    return spin


def _segmented(options: list[tuple[str, str]]) -> tuple[QWidget, QButtonGroup]:
    widget = QWidget()
    layout = QHBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(2)
    group = QButtonGroup(widget)
    group.setExclusive(True)
    for value, label in options:
        button = QToolButton()
        button.setText(label)
        button.setCheckable(True)
        button.setProperty("value", value)
        button.setMinimumWidth(38)
        group.addButton(button)
        layout.addWidget(button)
    layout.addStretch()
    return widget, group


class PropertiesPanel(QScrollArea):
    #: Requests from the panel to the window: front, back, duplicate, delete,
    #: align-left, align-hcenter, ... (see _arrange_group)
    action_requested = pyqtSignal(str)

    def __init__(self, model: EditorModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._model = model
        self._ids: list[str] = []
        self._updaters: list[Callable[[], None]] = []
        self._updating = False
        self._text_edit: QPlainTextEdit | QLineEdit | None = None
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMinimumWidth(300)
        model.elements_changed.connect(self._on_elements_changed)
        model.page_changed.connect(self._refresh_values)
        model.structure_changed.connect(self._on_structure_changed)
        model.document_replaced.connect(lambda: self.set_selection([]))
        self._page_info: Callable[[], str] = lambda: ""
        self._fonts = self._font_choices()
        self.set_selection([])

    @staticmethod
    def _font_choices() -> list[str]:
        styles = [s.value for s in FontStyle]
        names = sorted({f.stem for f in get_available_fonts()}, key=str.lower)
        return styles + [n for n in names if n not in styles]

    def set_page_info(self, provider: Callable[[], str]) -> None:
        self._page_info = provider
        if not self._ids:
            self.set_selection([])

    # --- Selection ---

    def set_selection(self, ids: list[str]) -> None:
        self._ids = [i for i in ids if self._model.document.find(i) is not None]
        self._updaters = []
        self._text_edit = None
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(12, 8, 12, 12)
        layout.setSpacing(10)
        if not self._ids:
            layout.addWidget(self._page_group())
            hint = QLabel(
                "Select an element to edit it.\n\n"
                "Tips: drag to move · handles to resize (Shift keeps proportions) · "
                "Alt disables snapping · arrow keys nudge · Ctrl+wheel zooms · "
                "double-click edits text."
            )
            hint.setObjectName("hint")
            hint.setWordWrap(True)
            layout.addWidget(hint)
        else:
            elements = [self._model.element(i) for i in self._ids]
            if len(elements) == 1:
                layout.addWidget(self._type_group(elements[0]))
                layout.addWidget(self._geometry_group())
            else:
                label = QLabel(f"{len(elements)} elements selected")
                label.setObjectName("hint")
                layout.addWidget(label)
            layout.addWidget(self._style_group())
            layout.addWidget(self._arrange_group(len(elements) > 1))
        layout.addStretch()
        self.setWidget(container)
        self._refresh_values()

    def focus_text(self) -> None:
        if self._text_edit is not None:
            self._text_edit.setFocus()
            if isinstance(self._text_edit, QPlainTextEdit):
                self._text_edit.selectAll()

    def _on_elements_changed(self, ids: list[str]) -> None:
        if set(ids) & set(self._ids):
            self._refresh_values()

    def _on_structure_changed(self) -> None:
        alive = [i for i in self._ids if self._model.document.find(i) is not None]
        if alive != self._ids:
            self.set_selection(alive)

    def _refresh_values(self) -> None:
        self._updating = True
        try:
            for update in self._updaters:
                update()
        finally:
            self._updating = False

    # --- Binding helpers ---

    def _elements(self) -> list[Element]:
        return [self._model.element(i) for i in self._ids]

    def _first(self) -> Element:
        return self._model.element(self._ids[0])

    def _set(self, field: str, value: Any, merge: bool = False) -> None:
        if self._updating:
            return
        updates = {e.id: {field: value} for e in self._elements() if hasattr(e, field)}
        key = f"{field}:{','.join(self._ids)}" if merge else None
        self._model.change(updates, f"Change {field.replace('_', ' ')}", key)

    def _bind_spin(self, spin: QDoubleSpinBox | QSpinBox, field: str) -> None:
        spin.valueChanged.connect(lambda v: self._set(field, v))
        self._updaters.append(lambda: spin.setValue(getattr(self._first(), field)))

    def _bind_check(self, check: QCheckBox, field: str) -> None:
        check.toggled.connect(lambda v: self._set(field, v))
        self._updaters.append(
            lambda: check.setChecked(all(getattr(e, field) for e in self._elements()))
        )

    def _bind_combo(
        self, combo: QComboBox, field: str, convert: Callable[[Any], Any] = str
    ) -> None:
        combo.currentIndexChanged.connect(
            lambda _: self._set(field, convert(combo.currentData()))
        )

        def update() -> None:
            value = getattr(self._first(), field)
            value = value.value if hasattr(value, "value") else value
            index = combo.findData(value)
            if index < 0 and combo.isEditable():
                combo.setEditText(str(value))
            else:
                combo.setCurrentIndex(index)

        self._updaters.append(update)

    def _bind_text(self, edit: QPlainTextEdit | QLineEdit, field: str) -> None:
        # Typing is debounced and merged into a single undo step
        timer = QTimer(edit)
        timer.setSingleShot(True)
        timer.setInterval(150)

        def text() -> str:
            if isinstance(edit, QPlainTextEdit):
                return edit.toPlainText()
            return edit.text()

        timer.timeout.connect(lambda: self._set(field, text(), merge=True))
        if isinstance(edit, QPlainTextEdit):
            edit.textChanged.connect(lambda: None if self._updating else timer.start())
        else:
            edit.textEdited.connect(lambda _: timer.start())

        def update() -> None:
            value = getattr(self._first(), field)
            if text() != value:
                if isinstance(edit, QPlainTextEdit):
                    edit.setPlainText(value)
                else:
                    edit.setText(value)

        self._updaters.append(update)
        self._text_edit = self._text_edit or edit

    def _bind_segmented(self, group: QButtonGroup, field: str) -> None:
        group.buttonClicked.connect(lambda b: self._set(field, b.property("value")))

        def update() -> None:
            value = getattr(self._first(), field)
            value = value.value if hasattr(value, "value") else value
            for button in group.buttons():
                button.setChecked(button.property("value") == value)

        self._updaters.append(update)

    # --- Groups ---

    def _page_group(self) -> QGroupBox:
        box = QGroupBox("Label")
        form = QFormLayout(box)
        info = QLabel()
        info.setWordWrap(True)
        self._updaters.append(lambda: info.setText(self._page_info()))
        form.addRow(info)
        document = self._model.document
        if document.auto_length or document.meta.get("roll"):
            auto = QCheckBox("Length follows content")
            auto.toggled.connect(
                lambda v: (
                    None
                    if self._updating
                    else self._model.change_page({"auto_length": v}, "Auto length")
                )
            )
            self._updaters.append(
                lambda: auto.setChecked(self._model.document.auto_length)
            )
            form.addRow(auto)
            length = _spin(5, 2286, 5)
            length.valueChanged.connect(
                lambda v: (
                    None
                    if self._updating
                    else self._model.change_page({"width_mm": v}, "Label length")
                )
            )

            def update_length() -> None:
                length.setValue(self._model.document.effective_width_mm())
                length.setEnabled(not self._model.document.auto_length)

            self._updaters.append(update_length)
            form.addRow("Length", length)
            end = _spin(0, 100, 1)
            end.valueChanged.connect(
                lambda v: (
                    None
                    if self._updating
                    else self._model.change_page({"end_margin_mm": v}, "End margin")
                )
            )
            self._updaters.append(
                lambda: end.setValue(self._model.document.end_margin_mm)
            )
            form.addRow("End margin", end)
        return box

    def _geometry_group(self) -> QGroupBox:
        box = QGroupBox("Position and size")
        grid = QGridLayout(box)
        for row, (a, b) in enumerate((("x_mm", "y_mm"), ("w_mm", "h_mm"))):
            for col, field in enumerate((a, b)):
                spin = _spin(-1000 if field in ("x_mm", "y_mm") else 0.5)
                self._bind_spin(spin, field)
                label = QLabel(field[0].upper())
                label.setObjectName("hint")
                grid.addWidget(label, row, col * 2)
                grid.addWidget(spin, row, col * 2 + 1)
        rotation = QComboBox()
        for degrees in (0, 90, 180, 270):
            rotation.addItem(f"{degrees}°", degrees)
        self._bind_combo(rotation, "rotation", int)
        label = QLabel("Rotate")
        label.setObjectName("hint")
        grid.addWidget(label, 2, 0)
        grid.addWidget(rotation, 2, 1, 1, 3)
        return box

    def _style_group(self) -> QGroupBox:
        box = QGroupBox("Style")
        layout = QHBoxLayout(box)
        invert = QCheckBox("White on black")
        self._bind_check(invert, "invert")
        lock = QCheckBox("Locked")
        self._bind_check(lock, "locked")
        layout.addWidget(invert)
        layout.addWidget(lock)
        layout.addStretch()
        return box

    def _arrange_group(self, multiple: bool) -> QGroupBox:
        box = QGroupBox("Arrange" + (" (to selection)" if multiple else " (to label)"))
        layout = QVBoxLayout(box)
        row = QHBoxLayout()
        for name, text, tip in (
            ("align-left", "⇤", "Align left"),
            ("align-hcenter", "↔", "Center horizontally"),
            ("align-right", "⇥", "Align right"),
            ("align-top", "⤒", "Align top"),
            ("align-vcenter", "↕", "Center vertically"),
            ("align-bottom", "⤓", "Align bottom"),
        ):
            button = QToolButton()
            button.setText(text)
            button.setToolTip(tip)
            button.setMinimumSize(34, 30)
            button.setStyleSheet("font-size: 16px;")
            button.clicked.connect(
                lambda _=False, n=name: self.action_requested.emit(n)
            )
            row.addWidget(button)
        if multiple:
            for name, text, tip in (
                ("distribute-h", "⋯", "Distribute horizontally"),
                ("distribute-v", "⋮", "Distribute vertically"),
            ):
                button = QToolButton()
                button.setText(text)
                button.setToolTip(tip)
                button.clicked.connect(
                    lambda _=False, n=name: self.action_requested.emit(n)
                )
                row.addWidget(button)
        row.addStretch()
        layout.addLayout(row)
        row = QHBoxLayout()
        for name, icon_name, tip in (
            ("front", "front", "Bring to front"),
            ("back", "back", "Send to back"),
            ("duplicate", "duplicate", "Duplicate (Ctrl+D)"),
            ("delete", "delete", "Delete (Del)"),
        ):
            button = QToolButton()
            button.setIcon(icons.icon(icon_name))
            button.setToolTip(tip)
            button.clicked.connect(
                lambda _=False, n=name: self.action_requested.emit(n)
            )
            row.addWidget(button)
        row.addStretch()
        layout.addLayout(row)
        return box

    def _type_group(self, element: Element) -> QGroupBox:
        if isinstance(element, TextElement):
            return self._text_group()
        if isinstance(element, QrElement):
            return self._qr_group()
        if isinstance(element, BarcodeElement):
            return self._barcode_group()
        if isinstance(element, ImageElement):
            return self._image_group()
        if isinstance(element, ShapeElement):
            return self._shape_group()
        return QGroupBox(element.DISPLAY_NAME)

    def _text_group(self) -> QGroupBox:
        box = QGroupBox("Text")
        form = QFormLayout(box)
        edit = QPlainTextEdit()
        edit.setPlaceholderText("Type your text…")
        edit.setFixedHeight(90)
        self._bind_text(edit, "text")
        form.addRow(edit)
        font = QComboBox()
        font.setEditable(False)
        for name in self._fonts:
            font.addItem(name, name)
        self._bind_combo(font, "font")
        form.addRow("Font", font)
        size_row = QHBoxLayout()
        auto = QCheckBox("Fit to box")
        size = _spin(2, 400, 1, " pt")
        size_row.addWidget(auto)
        size_row.addWidget(size)
        auto.toggled.connect(
            lambda fit: self._set("size_pt", None if fit else round(size.value(), 1))
        )
        size.valueChanged.connect(
            lambda v: None if auto.isChecked() else self._set("size_pt", v)
        )

        def update_size() -> None:
            value = self._first().size_pt  # type: ignore[attr-defined]
            auto.setChecked(value is None)
            size.setEnabled(value is not None)
            if value is not None:
                size.setValue(value)

        self._updaters.append(update_size)
        form.addRow("Size", size_row)
        align, group = _segmented(
            [
                (HAlign.LEFT.value, "Left"),
                (HAlign.CENTER.value, "Center"),
                (HAlign.RIGHT.value, "Right"),
            ]
        )
        self._bind_segmented(group, "align")
        form.addRow("Align", align)
        valign, vgroup = _segmented(
            [
                (VAlign.TOP.value, "Top"),
                (VAlign.MIDDLE.value, "Middle"),
                (VAlign.BOTTOM.value, "Bottom"),
            ]
        )
        self._bind_segmented(vgroup, "valign")
        form.addRow("", valign)
        spacing = _spin(0.7, 3, 0.05, "x")
        self._bind_spin(spacing, "line_spacing")
        form.addRow("Line spacing", spacing)
        return box

    def _qr_group(self) -> QGroupBox:
        box = QGroupBox("QR code")
        form = QFormLayout(box)
        edit = QPlainTextEdit()
        edit.setPlaceholderText("URL or text")
        edit.setFixedHeight(70)
        self._bind_text(edit, "data")
        form.addRow(edit)
        ec = QComboBox()
        for level, desc in (
            ("L", "L - 7%"),
            ("M", "M - 15%"),
            ("Q", "Q - 25%"),
            ("H", "H - 30%"),
        ):
            ec.addItem(desc, level)
        self._bind_combo(ec, "error_correction")
        form.addRow("Error correction", ec)
        quiet = QSpinBox()
        quiet.setRange(0, 8)
        quiet.setSuffix(" modules")
        self._bind_spin(quiet, "quiet_zone")
        form.addRow("Quiet zone", quiet)
        return box

    def _barcode_group(self) -> QGroupBox:
        box = QGroupBox("Barcode")
        form = QFormLayout(box)
        edit = QLineEdit()
        self._bind_text(edit, "data")
        form.addRow("Data", edit)
        symbology = QComboBox()
        for barcode_type in BarcodeType:
            symbology.addItem(barcode_type.value.upper(), barcode_type.value)
        self._bind_combo(symbology, "symbology")
        form.addRow("Type", symbology)
        text = QCheckBox("Show human-readable text")
        self._bind_check(text, "show_text")
        form.addRow(text)
        quiet = QCheckBox("Include quiet zone")
        self._bind_check(quiet, "quiet_zone")
        form.addRow(quiet)
        return box

    def _image_group(self) -> QGroupBox:
        box = QGroupBox("Image")
        form = QFormLayout(box)
        name = QLabel()
        name.setWordWrap(True)
        self._updaters.append(
            lambda: name.setText(self._first().filename or "(no image)")  # type: ignore[attr-defined]
        )
        choose = QPushButton("Choose image…")
        choose.clicked.connect(self._choose_image)
        form.addRow(name)
        form.addRow(choose)
        dither = QCheckBox("Dither (best for photos)")
        self._bind_check(dither, "dither")
        form.addRow(dither)
        threshold = QSlider(Qt.Orientation.Horizontal)
        threshold.setRange(1, 254)
        threshold.valueChanged.connect(lambda v: self._set("threshold", v, merge=True))

        def update_threshold() -> None:
            element = self._first()
            threshold.setValue(element.threshold)  # type: ignore[attr-defined]
            threshold.setEnabled(not element.dither)  # type: ignore[attr-defined]

        self._updaters.append(update_threshold)
        form.addRow("Threshold", threshold)
        aspect = QCheckBox("Keep proportions")
        self._bind_check(aspect, "keep_aspect")
        form.addRow(aspect)
        return box

    def _choose_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose image", "", IMAGE_FILTER)
        if not path:
            return
        replacement = ImageElement.from_file(path)
        self._model.change(
            {
                self._ids[0]: {
                    "data_b64": replacement.data_b64,
                    "filename": Path(path).name,
                }
            },
            "Change image",
        )

    def _shape_group(self) -> QGroupBox:
        box = QGroupBox("Shape")
        form = QFormLayout(box)
        kind = QComboBox()
        for shape in ShapeKind:
            kind.addItem(shape.value.capitalize(), shape.value)
        self._bind_combo(kind, "kind")
        form.addRow("Kind", kind)
        stroke = _spin(0.1, 20, 0.1)
        self._bind_spin(stroke, "stroke_mm")
        form.addRow("Line width", stroke)
        fill = QCheckBox("Filled")
        self._bind_check(fill, "fill")
        form.addRow(fill)
        radius = _spin(0, 50, 0.5)
        self._bind_spin(radius, "corner_radius_mm")
        form.addRow("Corner radius", radius)
        return box
