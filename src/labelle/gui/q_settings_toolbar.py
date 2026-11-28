from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from PyQt6 import QtCore
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QCheckBox, QComboBox, QLabel, QSpinBox, QToolBar, QWidget

from labelle.lib.constants import Direction

LOG = logging.getLogger(__name__)


FOREGROUND_COLOR__VALUES = ["black", "white", "yellow", "blue", "red", "green"]
BACKGROUND_COLOR__VALUES = ["white", "black", "yellow", "blue", "red", "green"]
HORIZONTAL_MARGIN_MM__MAX_VALUE = 100
MIN_LABEL_WIDTH_MM__MIN_VALUE = 300
PREVIEW_SHOW_MARGINS__DEFAULT_VALUE = False


@dataclass
class Settings:
    background_color: str
    foreground_color: str
    horizontal_margin_mm: float
    justify: Direction
    min_label_width_mm: float
    preview_show_margins: bool
    media: Any


class QSettingsToolbar(QToolBar):
    settings_changed_signal = QtCore.pyqtSignal(Settings, name="settingsChangedSignal")

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._background_color = QComboBox()
        self._foreground_color = QComboBox()
        self._horizontal_margin_mm = QSpinBox()
        self._justify = QComboBox()
        self._min_label_width_mm = QSpinBox()
        self._preview_show_margins = QCheckBox()
        self._labeler_margin_mm: int | None = None
        self._min_label_width_actions: list[QAction | None] = []
        self._media = QComboBox()
        self._min_label_width_label = QLabel("Min Label Length [mm]:")

        self._init_elements()
        self._init_connections()
        self._init_layout()
        self.on_settings_changed()

    def _init_elements(self) -> None:
        self._horizontal_margin_mm.setMaximum(HORIZONTAL_MARGIN_MM__MAX_VALUE)
        self._min_label_width_mm.setMaximum(MIN_LABEL_WIDTH_MM__MIN_VALUE)
        self._justify.addItems(d.value for d in Direction)
        self._foreground_color.addItems(FOREGROUND_COLOR__VALUES)
        self._background_color.addItems(BACKGROUND_COLOR__VALUES)
        self._preview_show_margins.setChecked(PREVIEW_SHOW_MARGINS__DEFAULT_VALUE)

    def update_labeler_context(
        self,
        media_options: list[tuple[str, Any]],
        installed_media: Any,
        minimum_horizontal_margin_mm: float,
        has_fixed_length: bool = False,
    ) -> None:
        """Reconfigure the toolbar for the capabilities of the selected labeler.

        Does not emit settings_changed_signal; call on_settings_changed afterwards.
        """
        widgets = (self._media, self._horizontal_margin_mm, self._min_label_width_mm)
        for widget in widgets:
            widget.blockSignals(True)
        try:
            self._media.clear()
            for name, media in media_options:
                self._media.addItem(name, media)
            values = [media for _, media in media_options]
            if installed_media in values:
                self._media.setCurrentIndex(values.index(installed_media))

            h_margins_mm = round(minimum_horizontal_margin_mm)
            self._horizontal_margin_mm.setMinimum(h_margins_mm)
            if (
                not self._horizontal_margin_mm.value()
                or self._labeler_margin_mm != h_margins_mm
            ):
                # Reset to the labeler's default when switching labelers
                self._horizontal_margin_mm.setValue(h_margins_mm)
            self._labeler_margin_mm = h_margins_mm
            self._min_label_width_mm.setMinimum(h_margins_mm * 2)

            # The label length of page-style media is fixed by the media
            for action in self._min_label_width_actions:
                if action is not None:
                    action.setVisible(not has_fixed_length)
        finally:
            for widget in widgets:
                widget.blockSignals(False)

    def _init_connections(self) -> None:
        self._background_color.currentTextChanged.connect(self.on_settings_changed)
        self._foreground_color.currentTextChanged.connect(self.on_settings_changed)
        self._horizontal_margin_mm.valueChanged.connect(self.on_settings_changed)
        self._justify.currentTextChanged.connect(self.on_settings_changed)
        self._min_label_width_mm.valueChanged.connect(self.on_settings_changed)
        self._preview_show_margins.stateChanged.connect(self.on_settings_changed)
        self._media.currentIndexChanged.connect(self.on_settings_changed)

    def _init_layout(self) -> None:
        self.addWidget(QLabel("Margin [mm]:"))
        self.addWidget(self._horizontal_margin_mm)
        self.addSeparator()
        self.addWidget(QLabel("Media:"))
        self.addWidget(self._media)
        self.addSeparator()
        self._min_label_width_actions = [
            self.addWidget(self._min_label_width_label),
            self.addWidget(self._min_label_width_mm),
        ]
        self.addSeparator()
        self.addWidget(QLabel("Justify:"))
        self.addWidget(self._justify)
        self.addSeparator()
        self.addWidget(QLabel("Tape Colors: "))
        self.addWidget(self._foreground_color)
        self.addWidget(QLabel(" on "))
        self.addWidget(self._background_color)
        self.addWidget(QLabel("Show margins:"))
        self.addWidget(self._preview_show_margins)

    @property
    def settings(self) -> Settings:
        return Settings(
            background_color=self._background_color.currentText(),
            foreground_color=self._foreground_color.currentText(),
            horizontal_margin_mm=self._horizontal_margin_mm.value(),
            justify=Direction(self._justify.currentText()),
            min_label_width_mm=self._min_label_width_mm.value(),
            preview_show_margins=self._preview_show_margins.isChecked(),
            media=self._media.currentData(),
        )

    def on_settings_changed(self) -> None:
        self.settings_changed_signal.emit(self.settings)
