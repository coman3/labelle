"""The label editor's main window."""

from __future__ import annotations

import logging
from pathlib import Path

from PIL import Image
from PyQt6.QtCore import QSettings, QSize, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QAction,
    QActionGroup,
    QCloseEvent,
    QIcon,
    QImage,
    QKeySequence,
    QPixmap,
)
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QDialogButtonBox,
    QDockWidget,
    QFileDialog,
    QGridLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QSizePolicy,
    QTabWidget,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from labelle.gui.editor import icons, theme
from labelle.gui.editor.canvas import CanvasState, LabelScene, LabelView
from labelle.gui.editor.model import EditorModel
from labelle.gui.editor.printer_panel import PrinterPanel
from labelle.gui.editor.properties import IMAGE_FILTER, PropertiesPanel
from labelle.gui.editor.templates import TEMPLATES, Template
from labelle.lib.constants import ICON_DIR
from labelle.lib.devices.finishing import Finishing
from labelle.lib.devices.labeler import Labeler, LabelerPrintError, PrintCancelledError
from labelle.lib.document import (
    DOCUMENT_SUFFIX,
    BarcodeElement,
    DocumentError,
    Element,
    ImageElement,
    LabelDocument,
    QrElement,
    ShapeElement,
    ShapeKind,
    TextElement,
)
from labelle.lib.document_render import (
    bitmap_to_preview,
    mm_to_dots,
    render_document,
)

LOG = logging.getLogger(__name__)
FILE_FILTER = f"Labelle labels (*{DOCUMENT_SUFFIX});;All files (*)"
TYPE_ICONS = {
    "text": "text",
    "qr": "qr",
    "barcode": "barcode",
    "image": "image",
    "shape": "rectangle",
}


class PrintWorker(QThread):
    progress = pyqtSignal(int, int, str)
    failed = pyqtSignal(str)
    cancelled_signal = pyqtSignal()

    def __init__(
        self,
        labeler: Labeler,
        page: Image.Image,
        copies: int,
        finishing: Finishing,
    ) -> None:
        super().__init__()
        self._labeler = labeler
        self._page = page
        self._copies = copies
        self._finishing = finishing
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:
        try:
            self._labeler.print_page(
                self._page,
                copies=self._copies,
                finishing=self._finishing,
                progress=lambda done, total, msg: self.progress.emit(done, total, msg),
                cancelled=lambda: self._cancel,
            )
        except PrintCancelledError:
            self.cancelled_signal.emit()
        except (LabelerPrintError, OSError, RuntimeError) as e:
            self.failed.emit(str(e))


class TemplateDialog(QDialog):
    """A gallery of starter templates, rendered for the current media."""

    def __init__(
        self, width: float, height: float, roll: bool, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("New label")
        self.resize(760, 520)
        self._size = (width, height, roll)
        layout = QVBoxLayout(self)
        title = QLabel(f"Start from a template  ·  {width:.0f} x {height:.0f} mm")
        title.setStyleSheet("font-size: 16px; font-weight: 600;")
        layout.addWidget(title)
        self._list = QListWidget()
        self._list.setViewMode(QListWidget.ViewMode.IconMode)
        self._list.setIconSize(QSize(200, 150))
        self._list.setGridSize(QSize(230, 210))
        self._list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self._list.setMovement(QListWidget.Movement.Static)
        self._list.setWordWrap(True)
        self._list.itemDoubleClicked.connect(lambda _: self.accept())
        ordered = sorted(TEMPLATES, key=lambda t: t.for_roll != roll)
        for template in ordered:
            item = QListWidgetItem(self._thumbnail(template), template.name)
            item.setToolTip(template.description)
            item.setData(Qt.ItemDataRole.UserRole, template.key)
            self._list.addItem(item)
        self._list.setCurrentRow(1 if len(ordered) > 1 else 0)
        layout.addWidget(self._list)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok is not None:
            ok.setText("Create")
            ok.setObjectName("accent")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _thumbnail(self, template: Template) -> QIcon:
        width, height, roll = self._size
        document = template.build(width, height, roll)
        dpi = 200 / max(document.effective_width_mm(), document.height_mm) * 25.4
        page = render_document(document, dpi).image
        preview = bitmap_to_preview(page.convert("1"))
        framed = Image.new("RGB", (preview.width + 2, preview.height + 2), "#c8ccd6")
        framed.paste(preview, (1, 1))
        data = framed.tobytes("raw", "RGB")
        image = QImage(
            data,
            framed.width,
            framed.height,
            framed.width * 3,
            QImage.Format.Format_RGB888,
        ).copy()
        return QIcon(QPixmap.fromImage(image))

    def selected(self) -> LabelDocument | None:
        item = self._list.currentItem()
        if item is None:
            return None
        key = item.data(Qt.ItemDataRole.UserRole)
        template = next(t for t in TEMPLATES if t.key == key)
        width, height, roll = self._size
        return template.build(width, height, roll)


class EditorWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self._settings = QSettings("labelle", "editor")
        self._path: Path | None = None
        self._icon_actions: list[tuple[QAction | QToolButton, str]] = []
        self._worker: PrintWorker | None = None

        self.printer = PrinterPanel()
        page = self.printer.labeler.page_setup()
        self.model = EditorModel(self._new_document_for_media())
        self.state = CanvasState(
            page=page,
            grid_mm=float(self._settings.value("grid_mm", 1.0)),
            show_grid=self._settings.value("show_grid", "true") == "true",
            snap=self._settings.value("snap", "true") == "true",
        )
        self.scene = LabelScene(self.model, self.state)
        self.view = LabelView(self.scene)
        self.properties = PropertiesPanel(self.model)
        self.properties.set_page_info(self._page_info)

        self.setWindowIcon(QIcon(str(ICON_DIR / "logo_small.png")))
        self.setCentralWidget(self.view)
        self._build_docks()
        self._build_actions()
        self._build_toolbar()
        self._build_menus()
        self._build_statusbar()
        self._connect()
        self._apply_page_setup(initial=True)
        geometry = self._settings.value("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        else:
            self.resize(1400, 860)
        self._update_title()
        QTimer.singleShot(0, self.view.fit_page)

    # --- Construction ---

    def _new_document_for_media(
        self, template: Template | None = None
    ) -> LabelDocument:
        setup = self.printer.labeler.page_setup()
        roll = setup.is_roll
        width = setup.width_mm if setup.width_mm is not None else 100.0
        build = template.build if template else TEMPLATES[1].build
        return build(width, setup.height_mm, roll)

    def _icon(self, target: QAction | QToolButton, name: str) -> None:
        target.setIcon(icons.icon(name))
        self._icon_actions.append((target, name))

    def _action(
        self,
        text: str,
        slot,
        shortcut: QKeySequence | QKeySequence.StandardKey | str | None = None,
        icon_name: str | None = None,
        tip: str | None = None,
        view_only: bool = False,
    ) -> QAction:
        action = QAction(text, self)
        if shortcut is not None:
            action.setShortcut(QKeySequence(shortcut))
        if icon_name:
            self._icon(action, icon_name)
        if tip or shortcut is not None:
            hint = action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
            action.setToolTip(f"{tip or text}" + (f"  ({hint})" if hint else ""))
        action.triggered.connect(lambda _=False: slot())
        if view_only:
            # Keyboard shortcuts that must not steal keys from text fields
            action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            self.view.addAction(action)
        else:
            self.addAction(action)
        return action

    def _build_actions(self) -> None:
        a = self._action
        self.act_new = a(
            "New…",
            self.new_document,
            QKeySequence.StandardKey.New,
            "new",
            "New label from a template",
        )
        self.act_open = a(
            "Open…", self.open_document, QKeySequence.StandardKey.Open, "open"
        )
        self.act_save = a(
            "Save", self.save_document, QKeySequence.StandardKey.Save, "save"
        )
        self.act_save_as = a(
            "Save as…",
            lambda: self.save_document(save_as=True),
            QKeySequence.StandardKey.SaveAs,
        )
        self.act_export = a("Export PNG…", self.export_png, "Ctrl+E", "export")
        self.act_print = a(
            "Print…", self.print_label, QKeySequence.StandardKey.Print, "print"
        )
        self.act_quit = a("Quit", self.close, QKeySequence.StandardKey.Quit)
        stack = self.model.undo_stack
        undo = stack.createUndoAction(self, "Undo")
        redo = stack.createRedoAction(self, "Redo")
        assert undo is not None and redo is not None
        self.act_undo: QAction = undo
        self.act_redo: QAction = redo
        self.act_undo.setShortcut(QKeySequence.StandardKey.Undo)
        self._icon(self.act_undo, "undo")
        self.act_redo.setShortcut(QKeySequence.StandardKey.Redo)
        self._icon(self.act_redo, "redo")
        self.addActions([self.act_undo, self.act_redo])
        self.act_cut = a("Cut", self.cut, QKeySequence.StandardKey.Cut, view_only=True)
        self.act_copy = a(
            "Copy",
            self.scene.copy_selection,
            QKeySequence.StandardKey.Copy,
            view_only=True,
        )
        self.act_paste = a(
            "Paste", self.scene.paste, QKeySequence.StandardKey.Paste, view_only=True
        )
        self.act_duplicate = a(
            "Duplicate", self.duplicate, "Ctrl+D", "duplicate", view_only=True
        )
        self.act_delete = a(
            "Delete",
            self.delete_selection,
            QKeySequence.StandardKey.Delete,
            "delete",
            view_only=True,
        )
        self.act_select_all = a(
            "Select all",
            lambda: self.scene.select_ids(self.model.ids),
            QKeySequence.StandardKey.SelectAll,
            view_only=True,
        )
        for key, dx, dy in (
            ("Left", -1, 0),
            ("Right", 1, 0),
            ("Up", 0, -1),
            ("Down", 0, 1),
        ):
            a(
                f"Nudge {key}",
                lambda dx=dx, dy=dy: self.nudge(dx, dy, 0.5),
                key,
                view_only=True,
            )
            a(
                f"Nudge {key} more",
                lambda dx=dx, dy=dy: self.nudge(dx, dy, 5.0),
                f"Shift+{key}",
                view_only=True,
            )
        self.act_zoom_in = a(
            "Zoom in",
            lambda: self.view.zoom_by(1.25),
            QKeySequence.StandardKey.ZoomIn,
            "zoom-in",
        )
        self.act_zoom_out = a(
            "Zoom out",
            lambda: self.view.zoom_by(0.8),
            QKeySequence.StandardKey.ZoomOut,
            "zoom-out",
        )
        self.act_fit = a("Fit label", self.view.fit_page, "Ctrl+0", "fit")
        self.act_actual = a(
            "Actual dots (1 dot = 1 pixel)", self.zoom_actual_dots, "Ctrl+1"
        )
        self.act_grid = a("Show grid", self.toggle_grid, "Ctrl+'", "grid")
        self.act_grid.setCheckable(True)
        self.act_grid.setChecked(self.state.show_grid)
        self.act_snap = a(
            "Snap",
            self.toggle_snap,
            "Ctrl+;",
            "snap",
            "Snap to grid, label and other elements (hold Alt to bypass)",
        )
        self.act_snap.setCheckable(True)
        self.act_snap.setChecked(self.state.snap)
        self.insert_actions = [
            a(
                "Text",
                lambda: self.insert("text"),
                "T",
                "text",
                "Add text",
                view_only=True,
            ),
            a(
                "QR code",
                lambda: self.insert("qr"),
                "Q",
                "qr",
                "Add a QR code",
                view_only=True,
            ),
            a(
                "Barcode",
                lambda: self.insert("barcode"),
                "B",
                "barcode",
                "Add a barcode",
                view_only=True,
            ),
            a(
                "Image…",
                lambda: self.insert("image"),
                "I",
                "image",
                "Add an image",
                view_only=True,
            ),
            a(
                "Rectangle",
                lambda: self.insert("rectangle"),
                "R",
                "rectangle",
                "Add a rectangle",
                view_only=True,
            ),
            a(
                "Ellipse",
                lambda: self.insert("ellipse"),
                "E",
                "ellipse",
                "Add an ellipse",
                view_only=True,
            ),
            a(
                "Line",
                lambda: self.insert("line"),
                "L",
                "line",
                "Add a line",
                view_only=True,
            ),
        ]

    def _build_toolbar(self) -> None:
        bar = QToolBar("Main")
        bar.setMovable(False)
        bar.setIconSize(QSize(20, 20))
        bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.addToolBar(bar)
        logo = QLabel()
        logo.setPixmap(
            QPixmap(str(ICON_DIR / "logo_small.png")).scaledToHeight(
                26, Qt.TransformationMode.SmoothTransformation
            )
        )
        logo.setContentsMargins(4, 0, 8, 0)
        bar.addWidget(logo)
        for action in (self.act_new, self.act_open, self.act_save):
            bar.addAction(action)
        bar.addSeparator()
        bar.addAction(self.act_undo)
        bar.addAction(self.act_redo)
        bar.addSeparator()
        for action in self.insert_actions:
            bar.addAction(action)
        bar.addSeparator()
        bar.addAction(self.act_zoom_out)
        self._zoom_label = QPushButton("100%")
        self._zoom_label.setFlat(True)
        self._zoom_label.setToolTip("Fit label (Ctrl+0)")
        self._zoom_label.setMinimumWidth(64)
        self._zoom_label.clicked.connect(self.view.fit_page)
        bar.addWidget(self._zoom_label)
        bar.addAction(self.act_zoom_in)
        bar.addAction(self.act_fit)
        bar.addSeparator()
        bar.addAction(self.act_grid)
        bar.addAction(self.act_snap)
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        bar.addWidget(spacer)
        self._printer_chip = QLabel()
        self._printer_chip.setObjectName("chip")
        bar.addWidget(self._printer_chip)
        self._print_button = QPushButton("  Print")
        self._print_button.setObjectName("accent")
        self._print_button.setIcon(icons.icon("print", theme.current().accent_text))
        self._print_button.clicked.connect(self.print_label)
        bar.addWidget(self._print_button)

    def _build_menus(self) -> None:
        menu_bar = self.menuBar()
        assert menu_bar is not None
        file_menu = menu_bar.addMenu("&File")
        assert file_menu is not None
        for action in (
            self.act_new,
            self.act_open,
            None,
            self.act_save,
            self.act_save_as,
            self.act_export,
            None,
            self.act_print,
            None,
            self.act_quit,
        ):
            if action is None:
                file_menu.addSeparator()
            else:
                file_menu.addAction(action)
        edit_menu = menu_bar.addMenu("&Edit")
        assert edit_menu is not None
        for action in (
            self.act_undo,
            self.act_redo,
            None,
            self.act_cut,
            self.act_copy,
            self.act_paste,
            self.act_duplicate,
            self.act_delete,
            None,
            self.act_select_all,
        ):
            if action is None:
                edit_menu.addSeparator()
            else:
                edit_menu.addAction(action)
        insert_menu = menu_bar.addMenu("&Insert")
        assert insert_menu is not None
        insert_menu.addActions(self.insert_actions)
        view_menu = menu_bar.addMenu("&View")
        assert view_menu is not None
        for action in (
            self.act_zoom_in,
            self.act_zoom_out,
            self.act_fit,
            self.act_actual,
            None,
            self.act_grid,
            self.act_snap,
        ):
            if action is None:
                view_menu.addSeparator()
            else:
                view_menu.addAction(action)
        grid_menu = view_menu.addMenu("Grid size")
        assert grid_menu is not None
        group = QActionGroup(self)
        for size in (0.5, 1.0, 2.0, 5.0):
            action = grid_menu.addAction(f"{size:g} mm")
            assert action is not None
            action.setCheckable(True)
            action.setChecked(abs(size - self.state.grid_mm) < 1e-6)
            action.triggered.connect(lambda _=False, s=size: self.set_grid(s))
            group.addAction(action)
        view_menu.addSeparator()
        theme_menu = view_menu.addMenu("Theme")
        assert theme_menu is not None
        theme_group = QActionGroup(self)
        current = self._settings.value("theme", "system")
        for key, label in (("system", "System"), ("light", "Light"), ("dark", "Dark")):
            action = theme_menu.addAction(label)
            assert action is not None
            action.setCheckable(True)
            action.setChecked(key == current)
            action.triggered.connect(lambda _=False, k=key: self.set_theme(k))
            theme_group.addAction(action)
        view_menu.addSeparator()
        for dock in (self._insert_dock, self._side_dock):
            view_menu.addAction(dock.toggleViewAction())
        help_menu = menu_bar.addMenu("&Help")
        assert help_menu is not None
        shortcuts = help_menu.addAction("Keyboard shortcuts")
        assert shortcuts is not None
        shortcuts.triggered.connect(self.show_shortcuts)

    def _build_docks(self) -> None:
        # Left: insert palette and layers
        left = QWidget()
        layout = QVBoxLayout(left)
        layout.setContentsMargins(10, 10, 10, 10)
        title = QLabel("Add to label")
        title.setObjectName("hint")
        layout.addWidget(title)
        grid = QGridLayout()
        grid.setSpacing(6)
        self._palette_buttons: list[QToolButton] = []
        layout.addLayout(grid)
        self._palette_grid = grid
        templates = QPushButton("  Templates…")
        templates.clicked.connect(self.new_document)
        self._templates_button = templates
        layout.addWidget(templates)
        layers_title = QLabel("Layers (top first)")
        layers_title.setObjectName("hint")
        layout.addSpacing(8)
        layout.addWidget(layers_title)
        self.layers = QListWidget()
        self.layers.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.layers.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.layers.setIconSize(QSize(18, 18))
        self.layers.itemSelectionChanged.connect(self._layers_selection_changed)
        model = self.layers.model()
        if model is not None:
            model.rowsMoved.connect(
                lambda *_: QTimer.singleShot(0, self._layers_reordered)
            )
        layout.addWidget(self.layers, 1)
        self._insert_dock = QDockWidget("Design", self)
        self._insert_dock.setObjectName("design-dock")
        self._insert_dock.setWidget(left)
        self._insert_dock.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetClosable
        )
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self._insert_dock)

        # Right: properties and printer
        self._tabs = QTabWidget()
        self._tabs.addTab(self.properties, "Properties")
        self._tabs.addTab(self.printer, "Printer")
        self._side_dock = QDockWidget("Inspector", self)
        self._side_dock.setObjectName("inspector-dock")
        self._side_dock.setWidget(self._tabs)
        self._side_dock.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetClosable
        )
        self._side_dock.setMinimumWidth(330)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self._side_dock)

    def _fill_palette(self) -> None:
        for i, action in enumerate(self.insert_actions):
            button = QToolButton()
            button.setDefaultAction(action)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            button.setIconSize(QSize(28, 28))
            button.setMinimumSize(QSize(72, 64))
            button.setText(action.text().rstrip("…"))
            self._palette_grid.addWidget(button, i // 3, i % 3)
            self._palette_buttons.append(button)
        self._icon(self._templates_button, "template")  # type: ignore[arg-type]

    def _build_statusbar(self) -> None:
        bar = self.statusBar()
        assert bar is not None
        self._status_cursor = QLabel()
        self._status_page = QLabel()
        self._status_warnings = QLabel()
        bar.addWidget(self._status_cursor)
        bar.addWidget(self._status_page)
        bar.addPermanentWidget(self._status_warnings)

    def _connect(self) -> None:
        self._fill_palette()
        self.scene.selection_ids_changed.connect(self._on_selection_changed)
        self.scene.cursor_moved.connect(
            lambda x, y: self._status_cursor.setText(f"{x:6.1f}, {y:6.1f} mm")
        )
        self.scene.edit_requested.connect(self._on_edit_requested)
        self.scene.context_action.connect(self.on_arrange)
        self.properties.action_requested.connect(self.on_arrange)
        self.view.zoom_changed.connect(self._on_zoom)
        self.view.files_dropped.connect(self._on_files_dropped)
        self.model.structure_changed.connect(self._refresh_layers)
        self.model.document_replaced.connect(self._refresh_layers)
        self.model.elements_changed.connect(lambda _: self._refresh_layers())
        self.model.elements_changed.connect(lambda _: self._update_warnings())
        self.model.structure_changed.connect(self._update_warnings)
        self.model.page_changed.connect(self._update_page_status)
        self.model.undo_stack.cleanChanged.connect(lambda _: self._update_title())
        self.printer.labeler_changed.connect(lambda: self._apply_page_setup())
        self.printer.settings_changed.connect(self._update_printer_chip)
        self._refresh_layers()

    # --- Page and media ---

    def _page_info(self) -> str:
        setup = self.printer.labeler.page_setup()
        document = self.model.document
        size = f"{document.effective_width_mm():.1f} x {document.height_mm:.1f} mm"
        kind = "roll" if setup.is_roll else "label"
        return f"{setup.description}\n{size} {kind} at {setup.dpi:g} dpi"

    def _apply_page_setup(self, initial: bool = False) -> None:
        """Make the page match the selected media."""
        setup = self.printer.labeler.page_setup()
        document = self.model.document
        values: dict = {"height_mm": round(setup.height_mm, 3)}
        if setup.is_roll:
            if not document.meta.get("roll"):
                values["auto_length"] = True
                values["width_mm"] = document.effective_width_mm()
        else:
            values["width_mm"] = round(setup.width_mm or document.width_mm, 3)
            values["auto_length"] = False
        document.meta["roll"] = setup.is_roll
        document.meta["media"] = setup.description
        self.model._set_page(values)  # follows the printer, so not undoable
        self.scene.set_page_setup(setup)
        self.properties.set_selection(self.scene.selected_ids())
        self._update_page_status()
        self._update_printer_chip()
        self._update_warnings()
        if not initial:
            QTimer.singleShot(0, self.view.fit_page)

    def _update_page_status(self) -> None:
        document = self.model.document
        setup = self.printer.labeler.page_setup()
        self._status_page.setText(
            f"{document.effective_width_mm():.1f} x {document.height_mm:.1f} mm · "
            f"{setup.dpi:g} dpi · "
            f"{mm_to_dots(document.effective_width_mm(), setup.dpi)}"
            f" x {setup.height_px} dots"
        )

    def _update_printer_chip(self) -> None:
        ready = self.printer.has_printer()
        name = self.printer.printer_name() if ready else "No printer"
        copies = self.printer.copies
        self._printer_chip.setText(
            name + (f"  ·  {copies} copies" if copies > 1 else "")
        )
        self._printer_chip.setProperty("state", "ok" if ready else "warn")
        style = self._printer_chip.style()
        if style is not None:
            style.unpolish(self._printer_chip)
            style.polish(self._printer_chip)
        self._print_button.setEnabled(ready)
        self.act_print.setEnabled(ready)
        self._print_button.setToolTip(
            "Print (Ctrl+P)" if ready else "Connect a printer to print"
        )

    def _update_warnings(self) -> None:
        errors = self.scene.errors()
        outside = self._elements_outside_page()
        parts = []
        if errors:
            parts.append(f"⚠ {len(errors)} element(s) can't render")
        if outside:
            parts.append(f"⚠ {len(outside)} element(s) outside the label")
        self._status_warnings.setText("   ".join(parts))
        self._status_warnings.setToolTip("\n".join(errors.values()))

    def _elements_outside_page(self) -> list[Element]:
        document = self.model.document
        width, height = document.effective_width_mm(), document.height_mm
        eps = 0.01
        return [
            e
            for e in document.elements
            if e.x_mm < -eps
            or e.y_mm < -eps
            or e.x_mm + e.w_mm > width + eps
            or e.y_mm + e.h_mm > height + eps
        ]

    # --- Layers ---

    def _refresh_layers(self) -> None:
        self.layers.blockSignals(True)
        self.layers.clear()
        selected = set(self.scene.selected_ids())
        for element in reversed(self.model.document.elements):
            text = element.summary + ("  🔒" if element.locked else "")
            icon_name = TYPE_ICONS.get(element.TYPE, "rectangle")
            if isinstance(element, ShapeElement):
                icon_name = element.kind.value
            item = QListWidgetItem(icons.icon(icon_name), text)
            item.setData(Qt.ItemDataRole.UserRole, element.id)
            if element.id in self.scene.errors():
                item.setForeground(Qt.GlobalColor.red)
            self.layers.addItem(item)
            item.setSelected(element.id in selected)
        self.layers.blockSignals(False)

    def _layers_selection_changed(self) -> None:
        ids = [i.data(Qt.ItemDataRole.UserRole) for i in self.layers.selectedItems()]
        self.scene.select_ids(ids)

    def _layers_reordered(self) -> None:
        ids = [
            self.layers.item(row).data(Qt.ItemDataRole.UserRole)  # type: ignore[union-attr]
            for row in range(self.layers.count())
        ]
        self.model.reorder(list(reversed(ids)))

    # --- Selection and editing ---

    def _on_selection_changed(self, ids: list[str]) -> None:
        self.properties.set_selection(ids)
        if ids:
            self._tabs.setCurrentWidget(self.properties)
        self.layers.blockSignals(True)
        for row in range(self.layers.count()):
            item = self.layers.item(row)
            if item is not None:
                item.setSelected(item.data(Qt.ItemDataRole.UserRole) in ids)
        self.layers.blockSignals(False)

    def _on_edit_requested(self, element_id: str) -> None:
        self.scene.select_ids([element_id])
        self._tabs.setCurrentWidget(self.properties)
        self.properties.focus_text()

    def insert(self, kind: str) -> None:
        page = self.scene.page_rect()
        document = self.model.document
        pw = page.width() if not document.auto_length else max(60.0, page.height() * 3)
        ph = page.height()
        x0 = 0.0
        if document.auto_length and document.elements:
            x0 = document.content_extent_mm() + 2
        element: Element
        if kind == "text":
            element = TextElement(w_mm=pw * 0.6, h_mm=ph * 0.2, text="Text")
        elif kind == "qr":
            side = min(pw, ph) * 0.4
            element = QrElement(w_mm=side, h_mm=side)
        elif kind == "barcode":
            element = BarcodeElement(w_mm=min(pw * 0.7, 80), h_mm=min(ph * 0.3, 25))
        elif kind == "image":
            path, _ = QFileDialog.getOpenFileName(self, "Add image", "", IMAGE_FILTER)
            if not path:
                return
            element = self._image_element(path, pw * 0.5, ph * 0.5)
        else:
            shape = ShapeKind(kind)
            if shape == ShapeKind.LINE:
                element = ShapeElement(kind=shape, w_mm=pw * 0.8, h_mm=2)
            else:
                element = ShapeElement(kind=shape, w_mm=pw * 0.4, h_mm=ph * 0.3)
        if document.auto_length:
            element.x_mm = x0 + (4 if not document.elements else 0)
        else:
            element.x_mm = round((pw - element.w_mm) / 2, 1)
        element.y_mm = round((ph - element.h_mm) / 2, 1)
        self.model.add([element])
        self.scene.select_ids([element.id])
        if kind == "text":
            self.properties.focus_text()

    def _image_element(self, path: str, max_w: float, max_h: float) -> ImageElement:
        element = ImageElement.from_file(path)
        try:
            with Image.open(path) as image:
                aspect = image.width / max(1, image.height)
        except OSError:
            aspect = 1.0
        w = max_w
        h = w / aspect
        if h > max_h:
            h = max_h
            w = h * aspect
        element.w_mm, element.h_mm = round(w, 2), round(h, 2)
        return element

    def _on_files_dropped(self, paths: list[str], x: float, y: float) -> None:
        for path in paths:
            if path.endswith(DOCUMENT_SUFFIX):
                self.open_document(path)
                return
        page = self.scene.page_rect()
        elements: list[Element] = []
        for path in paths:
            try:
                element = self._image_element(
                    path, page.width() * 0.5, page.height() * 0.5
                )
            except OSError:
                continue
            element.x_mm, element.y_mm = round(x, 1), round(y, 1)
            elements.append(element)
        self.model.add(elements, "Drop images")
        self.scene.select_ids([e.id for e in elements])

    def delete_selection(self) -> None:
        self.model.remove(self.scene.selected_ids())

    def cut(self) -> None:
        self.scene.copy_selection()
        self.delete_selection()

    def duplicate(self) -> None:
        clones = []
        for element_id in self.scene.selected_ids():
            clone = self.model.element(element_id).clone()
            clone.x_mm += 2
            clone.y_mm += 2
            clone.locked = False
            clones.append(clone)
        self.model.add(clones, "Duplicate")
        self.scene.select_ids([c.id for c in clones])

    def nudge(self, dx: int, dy: int, step: float) -> None:
        updates = {}
        for element_id in self.scene.selected_ids():
            element = self.model.element(element_id)
            if element.locked:
                continue
            updates[element_id] = {
                "x_mm": round(element.x_mm + dx * step, 3),
                "y_mm": round(element.y_mm + dy * step, 3),
            }
        if updates:
            self.model.change(updates, "Nudge", merge_key="nudge:" + ",".join(updates))

    def on_arrange(self, action: str) -> None:
        ids = self.scene.selected_ids()
        if action == "delete":
            self.delete_selection()
        elif action == "duplicate":
            self.duplicate()
        elif action == "cut":
            self.cut()
        elif action == "copy":
            self.scene.copy_selection()
        elif action == "paste":
            self.scene.paste()
        elif action == "lock":
            locked = all(self.model.element(i).locked for i in ids)
            self.model.change({i: {"locked": not locked} for i in ids}, "Lock")
        elif action in ("front", "back"):
            rest = [i for i in self.model.ids if i not in ids]
            self.model.reorder(
                rest + ids if action == "front" else ids + rest,
                "Bring to front" if action == "front" else "Send to back",
            )
        elif action.startswith("align-"):
            self._align(ids, action[len("align-") :])
        elif action.startswith("distribute-"):
            self._distribute(ids, action[len("distribute-") :])

    def _align(self, ids: list[str], how: str) -> None:
        elements = [self.model.element(i) for i in ids]
        if not elements:
            return
        if len(elements) == 1:
            left, top = 0.0, 0.0
            right = self.model.document.effective_width_mm()
            bottom = self.model.document.height_mm
        else:
            left = min(e.x_mm for e in elements)
            top = min(e.y_mm for e in elements)
            right = max(e.x_mm + e.w_mm for e in elements)
            bottom = max(e.y_mm + e.h_mm for e in elements)
        updates = {}
        for e in elements:
            if how == "left":
                updates[e.id] = {"x_mm": left}
            elif how == "right":
                updates[e.id] = {"x_mm": right - e.w_mm}
            elif how == "hcenter":
                updates[e.id] = {"x_mm": (left + right - e.w_mm) / 2}
            elif how == "top":
                updates[e.id] = {"y_mm": top}
            elif how == "bottom":
                updates[e.id] = {"y_mm": bottom - e.h_mm}
            elif how == "vcenter":
                updates[e.id] = {"y_mm": (top + bottom - e.h_mm) / 2}
        updates = {
            i: {k: round(v, 3) for k, v in u.items()} for i, u in updates.items()
        }
        self.model.change(updates, "Align")

    def _distribute(self, ids: list[str], axis: str) -> None:
        elements = [self.model.element(i) for i in ids]
        if len(elements) < 3:
            return
        pos, size = ("x_mm", "w_mm") if axis == "h" else ("y_mm", "h_mm")
        elements.sort(key=lambda e: getattr(e, pos))
        start = getattr(elements[0], pos)
        end = getattr(elements[-1], pos) + getattr(elements[-1], size)
        total = sum(getattr(e, size) for e in elements)
        gap = (end - start - total) / (len(elements) - 1)
        updates = {}
        cursor = start
        for e in elements:
            updates[e.id] = {pos: round(cursor, 3)}
            cursor += getattr(e, size) + gap
        self.model.change(updates, "Distribute")

    # --- View ---

    def _on_zoom(self, scale: float) -> None:
        dots_per_mm = self.printer.labeler.page_setup().dpi / 25.4
        self._zoom_label.setText(f"{scale / dots_per_mm * 100:.0f}%")
        self._zoom_label.setToolTip(
            "Zoom relative to printer dots (100% = one dot per screen pixel). "
            "Click to fit."
        )

    def zoom_actual_dots(self) -> None:
        self.view.set_scale(self.printer.labeler.page_setup().dpi / 25.4)

    def toggle_grid(self) -> None:
        self.state.show_grid = self.act_grid.isChecked()
        self._settings.setValue(
            "show_grid", "true" if self.state.show_grid else "false"
        )
        self.scene.update()

    def toggle_snap(self) -> None:
        self.state.snap = self.act_snap.isChecked()
        self._settings.setValue("snap", "true" if self.state.snap else "false")

    def set_grid(self, size: float) -> None:
        self.state.grid_mm = size
        self._settings.setValue("grid_mm", size)
        self.scene.update()

    def set_theme(self, key: str) -> None:
        self._settings.setValue("theme", key)
        app: object = QApplication.instance()
        if not isinstance(app, QApplication):
            return
        theme.apply(app, None if key == "system" else key == "dark")
        for target, name in self._icon_actions:
            target.setIcon(icons.icon(name))
        self._print_button.setIcon(icons.icon("print", theme.current().accent_text))
        for item in self.scene.element_items():
            item.refresh()
        self._refresh_layers()
        self.scene.update()

    def show_shortcuts(self) -> None:
        QMessageBox.information(
            self,
            "Keyboard shortcuts",
            "T / Q / B / I / R / E / L  add text, QR, barcode, image, rectangle, "
            "ellipse, line\n"
            "Arrows  nudge 0.5 mm (Shift: 5 mm)\n"
            "Shift + drag handle  keep proportions\n"
            "Alt + drag  disable snapping\n"
            "Ctrl + wheel  zoom · middle-drag  pan\n"
            "Ctrl+0  fit · Ctrl+1  actual printer dots\n"
            "Ctrl+D  duplicate · Del  delete · Ctrl+A  select all\n"
            "Double-click  edit text\n"
            "Ctrl+P  print · Ctrl+E  export PNG",
        )

    # --- Files ---

    def _update_title(self) -> None:
        name = self._path.name if self._path else "Untitled"
        dirty = "" if self.model.undo_stack.isClean() else " •"
        self.setWindowTitle(f"{name}{dirty} - Labelle")

    def _confirm_discard(self) -> bool:
        if self.model.undo_stack.isClean():
            return True
        answer = QMessageBox.question(
            self,
            "Unsaved changes",
            "Save your changes first?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self.save_document()
        return answer == QMessageBox.StandardButton.Discard

    def new_document(self) -> None:
        if not self._confirm_discard():
            return
        setup = self.printer.labeler.page_setup()
        width = setup.width_mm if setup.width_mm is not None else 100.0
        dialog = TemplateDialog(width, setup.height_mm, setup.is_roll, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        document = dialog.selected()
        if document is None:
            return
        self._path = None
        self.model.replace_document(document)
        self._apply_page_setup()
        self._update_title()

    def open_document(self, path: str | None = None) -> None:
        if not self._confirm_discard():
            return
        if path is None:
            start = str(self._settings.value("last_dir", str(Path.home())))
            path, _ = QFileDialog.getOpenFileName(
                self, "Open label", start, FILE_FILTER
            )
            if not path:
                return
        try:
            document = LabelDocument.load(path)
        except (OSError, DocumentError, KeyError, ValueError) as e:
            QMessageBox.warning(self, "Cannot open label", str(e))
            return
        self._path = Path(path)
        self._settings.setValue("last_dir", str(self._path.parent))
        setup = self.printer.labeler.page_setup()
        self.model.replace_document(document)
        if abs(document.height_mm - setup.height_mm) > 0.5:
            bar = self.statusBar()
            if bar is not None:
                bar.showMessage(
                    "This label was designed for "
                    f"{document.meta.get('media', 'other media')}"
                    f"; it has been fitted to {setup.description}.",
                    8000,
                )
        self._apply_page_setup()
        self.model.undo_stack.setClean()
        self._update_title()

    def save_document(self, save_as: bool = False) -> bool:
        path = self._path
        if path is None or save_as:
            start = str(self._settings.value("last_dir", str(Path.home())))
            chosen, _ = QFileDialog.getSaveFileName(
                self,
                "Save label",
                str(Path(start) / f"label{DOCUMENT_SUFFIX}"),
                FILE_FILTER,
            )
            if not chosen:
                return False
            if not chosen.endswith(DOCUMENT_SUFFIX):
                chosen += DOCUMENT_SUFFIX
            path = Path(chosen)
        try:
            self.model.document.save(path)
        except OSError as e:
            QMessageBox.warning(self, "Cannot save", str(e))
            return False
        self._path = path
        self._settings.setValue("last_dir", str(path.parent))
        self.model.undo_stack.setClean()
        self._update_title()
        return True

    def render_page(self) -> tuple[Image.Image, dict[str, str]]:
        """Render the document exactly as it will be printed."""
        setup = self.printer.labeler.page_setup()
        document = self.model.document
        width_px = setup.width_px or mm_to_dots(
            document.effective_width_mm(), setup.dpi
        )
        result = render_document(document, setup.dpi, (width_px, setup.height_px))
        return result.image, result.errors

    def export_png(self) -> None:
        start = str(self._settings.value("last_dir", str(Path.home())))
        stem = self._path.name.removesuffix(DOCUMENT_SUFFIX) if self._path else "label"
        path, _ = QFileDialog.getSaveFileName(
            self, "Export PNG", str(Path(start) / f"{stem}.png"), "PNG image (*.png)"
        )
        if not path:
            return
        page, _ = self.render_page()
        dpi = self.printer.labeler.page_setup().dpi
        bitmap_to_preview(page).save(path, dpi=(dpi, dpi))
        bar = self.statusBar()
        if bar is not None:
            bar.showMessage(f"Exported {path}", 5000)

    # --- Printing ---

    def print_label(self) -> None:
        labeler = self.printer.labeler
        if not labeler.is_ready:
            QMessageBox.information(self, "Print", "Connect a printer first.")
            return
        if self._worker is not None:
            return
        page, errors = self.render_page()
        problems = []
        if errors:
            problems.append(
                f"{len(errors)} element(s) can't be rendered and will be blank."
            )
        outside = self._elements_outside_page()
        if outside:
            problems.append(f"{len(outside)} element(s) extend past the label edge.")
        if problems:
            answer = QMessageBox.question(
                self, "Print anyway?", "\n".join(problems) + "\n\nPrint anyway?"
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        copies = self.printer.copies
        finishing = self.printer.finishing()
        worker = PrintWorker(labeler, page, copies, finishing)
        dialog = QProgressDialog("Sending to printer…", "Cancel", 0, copies, self)
        dialog.setWindowTitle("Printing")
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setMinimumDuration(400)
        dialog.canceled.connect(worker.cancel)

        def on_progress(done: int, total: int, message: str) -> None:
            dialog.setMaximum(total)
            dialog.setValue(done)
            dialog.setLabelText(message)

        def on_finished() -> None:
            dialog.reset()
            self._worker = None
            self._print_button.setEnabled(True)

        def on_failed(message: str) -> None:
            QMessageBox.warning(self, "Printing failed", message)

        worker.progress.connect(on_progress)
        worker.failed.connect(on_failed)
        worker.cancelled_signal.connect(
            lambda: self.statusBar().showMessage("Printing cancelled", 5000)  # type: ignore[union-attr]
        )
        worker.finished.connect(on_finished)
        self._worker = worker
        self._print_button.setEnabled(False)
        worker.start()

    # --- Lifecycle ---

    def closeEvent(self, event: QCloseEvent | None) -> None:
        assert event is not None
        if self._worker is not None:
            QMessageBox.information(self, "Printing", "Wait for printing to finish.")
            event.ignore()
            return
        if not self._confirm_discard():
            event.ignore()
            return
        self._settings.setValue("geometry", self.saveGeometry())
        event.accept()
