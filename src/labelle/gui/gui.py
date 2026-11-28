import logging
import sys

from PIL import Image
from PyQt6 import QtCore
from PyQt6.QtCore import QCommandLineOption, QCommandLineParser
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QVBoxLayout, QWidget

from labelle.gui.common import crash_msg_box
from labelle.gui.q_actions import QActions
from labelle.gui.q_device_selector import QDeviceSelector
from labelle.gui.q_labels_list import QLabelList
from labelle.gui.q_render import QRender
from labelle.gui.q_settings_toolbar import QSettingsToolbar, Settings
from labelle.lib.constants import ICON_DIR
from labelle.lib.devices.device_manager import DeviceManager
from labelle.lib.devices.dymo_labeler import DymoLabeler
from labelle.lib.devices.factory import labeler_class_for_device
from labelle.lib.devices.labeler import Labeler, LabelerPrintError
from labelle.lib.env_config import is_verbose_env_vars
from labelle.lib.logger import configure_logging, set_not_verbose
from labelle.lib.render_engines import RenderContext
from labelle.lib.utils import system_run

LOG = logging.getLogger(__name__)


class LabelleWindow(QWidget):
    _label_bitmap_to_print: Image.Image | None
    _device_manager: DeviceManager
    _labeler: Labeler
    _render_context: RenderContext
    _render_widget: QWidget

    def __init__(self) -> None:
        super().__init__()
        self._label_bitmap_to_print = None
        self._detected_device = None

        self._window_layout = QVBoxLayout()

        self._device_selector = QDeviceSelector(self)
        self._label_list = QLabelList()
        self._render = QRender(self)
        self._actions = QActions(self)
        self._settings_toolbar = QSettingsToolbar(self)
        self._render_widget = QWidget(self)

        self._init_elements()
        self._init_connections()
        self._init_layout()

        self._device_selector.repopulate()
        self._settings_toolbar.on_settings_changed()
        self._label_list.populate()
        self._label_list.render_label()

    def _init_elements(self) -> None:
        self.setWindowTitle("Labelle GUI")
        self.setWindowIcon(QIcon(str(ICON_DIR / "logo_small.png")))
        self.setGeometry(200, 200, 1100, 400)

        self._device_manager = DeviceManager()
        self._labeler = DymoLabeler()
        self._update_labeler_context()

    def _update_labeler_context(self) -> None:
        self._settings_toolbar.update_labeler_context(
            media_options=self._labeler.media_options,
            installed_media=self._labeler.media,
            minimum_horizontal_margin_mm=self._labeler.minimum_horizontal_margin_mm,
            has_fixed_length=self._labeler.fixed_length_px is not None,
        )

    def _init_connections(self) -> None:
        self._label_list.renderPrintPreviewSignal.connect(self._update_preview_render)
        self._label_list.renderPrintPayloadSignal.connect(self._update_print_render)
        self._actions.print_label_signal.connect(self._on_print_label)
        self._settings_toolbar.settings_changed_signal.connect(
            self._on_settings_changed
        )
        self._device_selector.selectedDeviceChangedSignal.connect(
            self._on_device_selected
        )

    def _init_layout(self) -> None:
        self._actions.setParent(self._render_widget)
        self._render.setParent(self._render_widget)

        render_layout = QHBoxLayout(self._render_widget)
        render_layout.addWidget(
            self._render, alignment=QtCore.Qt.AlignmentFlag.AlignRight
        )
        render_layout.addWidget(
            self._actions, alignment=QtCore.Qt.AlignmentFlag.AlignRight
        )

        self._window_layout.addWidget(self._device_selector)
        self._window_layout.addWidget(self._settings_toolbar)
        self._window_layout.addWidget(self._label_list)
        self._window_layout.addWidget(self._render_widget)
        self.setLayout(self._window_layout)

    def _on_settings_changed(self, settings: Settings) -> None:
        assert self._labeler is not None
        if settings.media is not None:
            self._labeler.media = settings.media

        # Update render context
        self._render_context = RenderContext(
            foreground_color=settings.foreground_color,
            background_color=settings.background_color,
            height_px=self._labeler.height_px,
            preview_show_margins=settings.preview_show_margins,
            dpi=self._labeler.dpi,
        )
        self._label_list.update_params(
            labeler=self._labeler,
            h_margin_mm=settings.horizontal_margin_mm,
            min_label_width_mm=settings.min_label_width_mm,
            render_context=self._render_context,
            justify=settings.justify,
        )

        is_ready = self._labeler.is_ready
        self._settings_toolbar.setEnabled(is_ready)
        self._label_list.setEnabled(is_ready)
        self._render_widget.setEnabled(is_ready)

    def _update_preview_render(self, preview_bitmap: Image.Image) -> None:
        self._render.update_preview_render(preview_bitmap)

    def _update_print_render(self, label_bitmap_to_print) -> None:
        self._label_bitmap_to_print = label_bitmap_to_print

    def _on_print_label(self) -> None:
        try:
            if self._label_bitmap_to_print is None:
                raise RuntimeError("No label to print! Call update_label_render first.")
            assert self._labeler is not None
            self._labeler.print(self._label_bitmap_to_print)
        except LabelerPrintError as err:
            crash_msg_box(self, "Printing Failed!", err)

    def _on_device_selected(self) -> None:
        device = self._device_selector.selected_device
        if device is not None:
            labeler_class = labeler_class_for_device(device)
            if not isinstance(self._labeler, labeler_class):
                self._labeler = labeler_class()
        self._labeler.device = device
        # The device may have reported its loaded media, so refresh the options
        self._update_labeler_context()
        self._settings_toolbar.on_settings_changed()


def parse(app) -> tuple[bool, list[str]]:
    """Parse the arguments and options of the given app object."""
    parser = QCommandLineParser()
    parser.addHelpOption()

    verbose_option = QCommandLineOption(["v", "verbose"], "Verbose output.")
    parser.addOption(verbose_option)
    classic_option = QCommandLineOption(
        ["classic"], "Use the classic (list-based) label editor."
    )
    parser.addOption(classic_option)
    parser.addPositionalArgument("file", "Label to open (*.labelle.json)", "[file]")
    parser.process(app)

    is_verbose = parser.isSet(verbose_option)
    if (not is_verbose) and (not is_verbose_env_vars()):
        # Neither the --verbose flag nor the environment variable is set.
        set_not_verbose()
    return parser.isSet(classic_option), parser.positionalArguments()


def main() -> None:
    configure_logging()
    with system_run():
        app = QApplication(sys.argv)
        app.setApplicationName("Labelle")
        app.setOrganizationName("labelle")
        classic, files = parse(app)
        window: QWidget
        if classic:
            window = LabelleWindow()
        else:
            from PyQt6.QtCore import QSettings

            from labelle.gui.editor import theme
            from labelle.gui.editor.window import EditorWindow

            choice = QSettings("labelle", "editor").value("theme", "system")
            theme.apply(app, None if choice == "system" else choice == "dark")
            editor = EditorWindow()
            if files:
                editor.open_document(files[0])
            window = editor
        window.show()
        sys.exit(app.exec())


if __name__ == "__main__":
    main()
