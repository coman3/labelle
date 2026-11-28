"""Printer, media, print quality and finishing (cutter) settings."""

from __future__ import annotations

import json
import logging
from typing import Any

from PyQt6.QtCore import QSettings, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from labelle.gui.editor import icons
from labelle.lib.devices.dymo_labeler import DymoLabeler
from labelle.lib.devices.finishing import (
    CUT_MODE_NAMES,
    CutMode,
    CutterError,
    Finishing,
    SerialCutter,
    SerialCutterConfig,
    TscCutterModule,
)
from labelle.lib.devices.labeler import Labeler
from labelle.lib.devices.online_device_manager import OnlineDeviceManager
from labelle.lib.devices.tsc_labeler import TscLabeler
from labelle.lib.devices.usb_device import LabelerKind, UsbDevice

LOG = logging.getLogger(__name__)

OFFLINE = "offline:"
BAUD_RATES = [1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200, 230400]


def _serial_ports() -> list[tuple[str, str]]:
    try:
        from serial.tools import list_ports
    except ImportError:  # pragma: no cover
        return []
    return [(p.device, f"{p.device} - {p.description}") for p in list_ports.comports()]


class PrinterPanel(QScrollArea):
    #: The labeler (printer kind, media, dpi) changed: the page must update
    labeler_changed = pyqtSignal()
    #: Something affecting printing (but not the page) changed
    settings_changed = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = QSettings("labelle", "editor")
        self._loading = True
        self._device_manager = OnlineDeviceManager()
        self._labelers: dict[LabelerKind, Labeler] = {
            LabelerKind.TSC: TscLabeler(),
            LabelerKind.DYMO: DymoLabeler(),
        }
        self._kind = LabelerKind(self._settings.value("kind", LabelerKind.TSC.value))
        self._device_hash: str | None = None
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._build()
        self._load_settings()
        self._device_manager.devices_changed_signal.connect(self._populate_printers)
        self._populate_printers()
        self._loading = False

    # --- Public API ---

    @property
    def labeler(self) -> Labeler:
        return self._labelers[self._kind]

    @property
    def copies(self) -> int:
        return self._copies.value()

    def set_copies(self, copies: int) -> None:
        self._copies.setValue(copies)

    def finishing(self) -> Finishing:
        mode = CutMode(self._cut_mode.currentData())
        return Finishing(mode, self._every_n.value(), self._every_mm.value())

    def has_printer(self) -> bool:
        return self.labeler.is_ready

    def printer_name(self) -> str:
        return self._printer.currentText()

    # --- UI ---

    def _build(self) -> None:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(12, 8, 12, 12)
        layout.setSpacing(10)

        printer_box = QGroupBox("Printer")
        form = QFormLayout(printer_box)
        self._printer = QComboBox()
        self._printer.currentIndexChanged.connect(self._on_printer_selected)
        form.addRow(self._printer)
        status_row = QHBoxLayout()
        self._status = QLabel("—")
        self._status.setObjectName("chip")
        check = QPushButton("Check status")
        check.setIcon(icons.icon("refresh"))
        check.setToolTip("Ask the printer for its status (nothing is printed)")
        check.clicked.connect(self.check_status)
        status_row.addWidget(self._status)
        status_row.addStretch()
        status_row.addWidget(check)
        form.addRow(status_row)
        self._error = QLabel()
        self._error.setObjectName("hint")
        self._error.setWordWrap(True)
        form.addRow(self._error)
        layout.addWidget(printer_box)

        media_box = QGroupBox("Media")
        form = QFormLayout(media_box)
        self._media = QComboBox()
        self._media.currentIndexChanged.connect(self._on_media_selected)
        form.addRow(self._media)
        self._media_hint = QLabel()
        self._media_hint.setObjectName("hint")
        self._media_hint.setWordWrap(True)
        form.addRow(self._media_hint)
        layout.addWidget(media_box)

        self._quality_box = QGroupBox("Print quality (TSC)")
        form = QFormLayout(self._quality_box)
        self._method = QComboBox()
        self._method.addItem("Media default", None)
        self._method.addItem("Direct thermal (no ribbon)", False)
        self._method.addItem("Thermal transfer (ink ribbon)", True)
        self._method.currentIndexChanged.connect(self._on_quality_changed)
        form.addRow("Method", self._method)
        self._speed = QComboBox()
        self._speed.addItem("Printer setting", None)
        for speed in (2, 3, 4, 5):
            self._speed.addItem(
                f"{speed} in/s" + (" (sharpest)" if speed == 2 else ""), speed
            )
        self._speed.currentIndexChanged.connect(self._on_quality_changed)
        form.addRow("Speed", self._speed)
        self._density = QSpinBox()
        self._density.setRange(-1, 15)
        self._density.setSpecialValueText("Printer setting")
        self._density.valueChanged.connect(self._on_quality_changed)
        form.addRow("Darkness", self._density)
        note = QLabel("The printer remembers speed, darkness and method.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        form.addRow(note)
        layout.addWidget(self._quality_box)

        job_box = QGroupBox("Job")
        form = QFormLayout(job_box)
        self._copies = QSpinBox()
        self._copies.setRange(1, 999)
        self._copies.valueChanged.connect(self.settings_changed)
        form.addRow("Copies", self._copies)
        layout.addWidget(job_box)

        self._finishing_box = QGroupBox("Finishing")
        form = QFormLayout(self._finishing_box)
        self._cutter = QComboBox()
        self._cutter.addItem("None (tear off)", None)
        self._cutter.addItem(TscCutterModule.DISPLAY_NAME, TscCutterModule.KIND)
        self._cutter.addItem(SerialCutter.DISPLAY_NAME, SerialCutter.KIND)
        self._cutter.currentIndexChanged.connect(self._on_finishing_changed)
        form.addRow("Cutter", self._cutter)
        self._cut_mode = QComboBox()
        for mode, name in CUT_MODE_NAMES.items():
            self._cut_mode.addItem(name, mode.value)
        self._cut_mode.currentIndexChanged.connect(self._on_finishing_changed)
        form.addRow("Cut", self._cut_mode)
        self._every_n = QSpinBox()
        self._every_n.setRange(1, 999)
        self._every_n.setSuffix(" label(s)")
        self._every_n.valueChanged.connect(self._on_finishing_changed)
        form.addRow("Every", self._every_n)
        self._every_mm = QDoubleSpinBox()
        self._every_mm.setRange(5, 2000)
        self._every_mm.setSuffix(" mm")
        self._every_mm.setValue(100)
        self._every_mm.valueChanged.connect(self._on_finishing_changed)
        form.addRow("Every", self._every_mm)
        self._finishing_form = form
        layout.addWidget(self._finishing_box)

        self._serial_box = QGroupBox("Serial cutter")
        form = QFormLayout(self._serial_box)
        port_row = QHBoxLayout()
        self._port = QComboBox()
        self._port.setEditable(True)
        self._port.currentTextChanged.connect(self._on_finishing_changed)
        refresh = QPushButton()
        refresh.setIcon(icons.icon("refresh"))
        refresh.setToolTip("Rescan serial ports")
        refresh.clicked.connect(self._populate_ports)
        port_row.addWidget(self._port, 1)
        port_row.addWidget(refresh)
        form.addRow("Port", port_row)
        self._baud = QComboBox()
        for baud in BAUD_RATES:
            self._baud.addItem(str(baud), baud)
        self._baud.currentIndexChanged.connect(self._on_finishing_changed)
        form.addRow("Baud", self._baud)
        self._command = QLineEdit()
        self._command.setPlaceholderText(r"e.g. CUT\n  or  \x1bC")
        self._command.editingFinished.connect(self._on_finishing_changed)
        form.addRow("Cut command", self._command)
        self._ack = QLineEdit()
        self._ack.setPlaceholderText("optional, e.g. OK")
        self._ack.editingFinished.connect(self._on_finishing_changed)
        form.addRow("Wait for reply", self._ack)
        self._offset = QDoubleSpinBox()
        self._offset.setRange(0, 300)
        self._offset.setSuffix(" mm")
        self._offset.valueChanged.connect(self._on_finishing_changed)
        form.addRow("Blade offset", self._offset)
        self._backfeed = QCheckBox("Pull media back after cutting")
        self._backfeed.toggled.connect(self._on_finishing_changed)
        form.addRow(self._backfeed)
        test = QPushButton("Test cut")
        test.setIcon(icons.icon("cut"))
        test.setToolTip("Send one cut command to the cutter (the printer is not used)")
        test.clicked.connect(self._test_cut)
        form.addRow(test)
        hint = QLabel(
            "Blade offset is the distance from the printer's tear bar to the blade. "
            "Labelle waits for each label to finish, feeds it to the blade, cuts, "
            "and pulls back."
        )
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        form.addRow(hint)
        layout.addWidget(self._serial_box)

        layout.addStretch()
        self.setWidget(container)
        self._populate_ports()

    def _populate_ports(self) -> None:
        current = self._port.currentText()
        self._port.blockSignals(True)
        self._port.clear()
        for device, description in _serial_ports():
            self._port.addItem(description, device)
        self._port.setEditText(current or "/dev/ttyUSB0")
        self._port.blockSignals(False)

    # --- Printers ---

    def _populate_printers(self) -> None:
        self._printer.blockSignals(True)
        self._printer.clear()
        for device in self._device_manager.devices:
            if device.is_supported:
                self._printer.addItem(device.display_name, device.hash)
        self._printer.addItem(
            "Design for TSC (no printer)", OFFLINE + LabelerKind.TSC.value
        )
        self._printer.addItem(
            "Design for Dymo (no printer)", OFFLINE + LabelerKind.DYMO.value
        )
        index = self._printer.findData(self._device_hash) if self._device_hash else -1
        if index < 0:
            # Prefer a connected printer, else stay with the current kind
            index = (
                0
                if self._device_manager.devices
                else self._printer.findData(OFFLINE + self._kind.value)
            )
        self._printer.setCurrentIndex(max(0, index))
        self._printer.blockSignals(False)
        error = self._device_manager.last_scan_error
        self._error.setText(str(error) if error else "")
        self._error.setVisible(bool(error))
        self._on_printer_selected()

    def _device(self, device_hash: str) -> UsbDevice | None:
        for device in self._device_manager.devices:
            if device.hash == device_hash:
                return device
        return None

    def _on_printer_selected(self) -> None:
        data = self._printer.currentData()
        if data is None:
            return
        previous = (self._kind, self._device_hash)
        if data.startswith(OFFLINE):
            kind = LabelerKind(data[len(OFFLINE) :])
            device = None
        else:
            device = self._device(data)
            if device is None:
                return
            kind = device.kind
        new_hash = device.hash if device else None
        if (kind, new_hash) == previous and self.labeler.device is not None:
            return
        self._kind = kind
        self._device_hash = new_hash
        self._settings.setValue("kind", kind.value)
        self.labeler.device = device  # TSC: reads the loaded media size
        if device is not None and self.labeler.device is None:
            self._set_status("cannot open", "error")
        elif device is None:
            self._set_status("offline", "")
        else:
            self._set_status("connected", "ok")
        self._populate_media()
        self._quality_box.setVisible(kind == LabelerKind.TSC)
        self._finishing_box.setVisible(self.labeler.supports_finishing)
        self._on_finishing_changed()
        if not self._loading:
            self.labeler_changed.emit()

    def _set_status(self, text: str, state: str) -> None:
        self._status.setText(text)
        self._status.setProperty("state", state)
        style = self._status.style()
        if style is not None:
            style.unpolish(self._status)
            style.polish(self._status)

    def check_status(self) -> None:
        labeler = self.labeler
        if not labeler.is_ready:
            self._set_status("offline", "")
            return
        if isinstance(labeler, TscLabeler):
            status = labeler.query_status()
            self._set_status(status, "ok" if status == "ready" else "warn")
        else:
            self._set_status("connected", "ok")

    # --- Media ---

    def _populate_media(self) -> None:
        labeler = self.labeler
        self._media.blockSignals(True)
        self._media.clear()
        for name, media in labeler.media_options:
            self._media.addItem(name, media)
        values = [m for _, m in labeler.media_options]
        if labeler.media in values:
            self._media.setCurrentIndex(values.index(labeler.media))
        self._media.blockSignals(False)
        self._update_media_hint()

    def _on_media_selected(self) -> None:
        media = self._media.currentData()
        if media is None:
            return
        self.labeler.media = media
        if isinstance(self.labeler, TscLabeler):
            self._settings.setValue("tsc_media", self._media.currentText())
        self._update_media_hint()
        if not self._loading:
            self.labeler_changed.emit()

    def _update_media_hint(self) -> None:
        setup = self.labeler.page_setup()
        if setup.is_roll:
            text = f"Roll, {setup.height_mm:.0f} mm wide. Length follows the design."
        else:
            text = f"{setup.width_mm:.1f} x {setup.height_mm:.1f} mm label."
        labeler = self.labeler
        if isinstance(labeler, TscLabeler) and labeler.media.size.thermal_transfer:
            text += " Needs an ink ribbon (thermal transfer)."
        text += f" {setup.dpi:g} dpi."
        self._media_hint.setText(text)

    # --- Quality and finishing ---

    def _on_quality_changed(self) -> None:
        labeler = self._labelers[LabelerKind.TSC]
        assert isinstance(labeler, TscLabeler)
        labeler.thermal_transfer = self._method.currentData()
        labeler.speed = self._speed.currentData()
        density = self._density.value()
        labeler.density = None if density < 0 else density
        self._save_settings()
        self.settings_changed.emit()

    def _serial_config(self) -> SerialCutterConfig:
        text = self._port.currentText()
        index = self._port.findText(text)
        port = self._port.itemData(index) if index >= 0 else text
        return SerialCutterConfig(
            port=port or "/dev/ttyUSB0",
            baudrate=int(self._baud.currentData() or 9600),
            cut_command=self._command.text() or r"CUT\n",
            ack=self._ack.text(),
            offset_mm=self._offset.value(),
            backfeed=self._backfeed.isChecked(),
        )

    def _on_finishing_changed(self) -> None:
        kind = self._cutter.currentData()
        labeler = self._labelers[LabelerKind.TSC]
        assert isinstance(labeler, TscLabeler)
        if kind == TscCutterModule.KIND:
            labeler.cutter = TscCutterModule()
        elif kind == SerialCutter.KIND:
            labeler.cutter = SerialCutter(self._serial_config())
        else:
            labeler.cutter = None
        has_cutter = kind is not None
        self._cut_mode.setEnabled(has_cutter)
        if not has_cutter:
            self._cut_mode.setCurrentIndex(0)
        mode = CutMode(self._cut_mode.currentData())
        roll = self.labeler.page_setup().is_roll
        self._finishing_form.setRowVisible(
            self._every_n, mode == CutMode.EVERY_N_LABELS
        )
        self._finishing_form.setRowVisible(
            self._every_mm, mode == CutMode.EVERY_X_MM and roll
        )
        self._serial_box.setVisible(
            kind == SerialCutter.KIND and self.labeler.supports_finishing
        )
        self._save_settings()
        self.settings_changed.emit()

    def _test_cut(self) -> None:
        answer = QMessageBox.question(
            self,
            "Test cut",
            f"Send one cut command to the cutter on {self._serial_config().port}?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            SerialCutter(self._serial_config()).test_cut()
            QMessageBox.information(self, "Test cut", "Cut command sent.")
        except CutterError as e:
            QMessageBox.warning(self, "Test cut failed", str(e))

    # --- Persistence ---

    def _save_settings(self) -> None:
        if self._loading:
            return
        s = self._settings
        s.setValue("method", json.dumps(self._method.currentData()))
        s.setValue("speed", json.dumps(self._speed.currentData()))
        s.setValue("density", self._density.value())
        s.setValue("cutter", json.dumps(self._cutter.currentData()))
        s.setValue("cut_mode", self._cut_mode.currentData())
        s.setValue("every_n", self._every_n.value())
        s.setValue("every_mm", self._every_mm.value())
        config = self._serial_config()
        s.setValue("serial", json.dumps(config.__dict__))

    def _load_settings(self) -> None:
        s = self._settings

        def load_json(key: str) -> Any:
            try:
                return json.loads(str(s.value(key, "null")))
            except json.JSONDecodeError:
                return None

        def select(combo: QComboBox, value: Any) -> None:
            index = combo.findData(value)
            if index >= 0:
                combo.setCurrentIndex(index)

        select(self._method, load_json("method"))
        select(self._speed, load_json("speed"))
        self._density.setValue(int(s.value("density", -1)))
        select(self._cut_mode, s.value("cut_mode", CutMode.NONE.value))
        self._every_n.setValue(int(s.value("every_n", 1)))
        self._every_mm.setValue(float(s.value("every_mm", 100.0)))
        serial = load_json("serial") or {}
        config = SerialCutterConfig(
            **{
                k: v
                for k, v in serial.items()
                if k in SerialCutterConfig.__dataclass_fields__
            }
        )
        self._port.setEditText(config.port)
        select(self._baud, config.baudrate)
        self._command.setText(config.cut_command)
        self._ack.setText(config.ack)
        self._offset.setValue(config.offset_mm)
        self._backfeed.setChecked(config.backfeed)
        select(self._cutter, load_json("cutter"))
        # Restore the last TSC media by name
        media_name = s.value("tsc_media")
        tsc = self._labelers[LabelerKind.TSC]
        for name, media in tsc.media_options:
            if name == media_name:
                tsc.media = media
        self._on_quality_changed()
