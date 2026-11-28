import logging

from PIL import Image, ImageQt
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QGraphicsDropShadowEffect, QLabel, QWidget

LOG = logging.getLogger(__name__)


class QRender(QLabel):
    MAX_PREVIEW_HEIGHT_PX = 400

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._init_elements()

    def _init_elements(self) -> None:
        shadow = QGraphicsDropShadowEffect()
        shadow.setBlurRadius(15)
        self.setGraphicsEffect(shadow)

    def update_preview_render(self, preview_bitmap: Image.Image) -> None:
        qim = ImageQt.ImageQt(preview_bitmap)
        q_image = QPixmap.fromImage(qim)
        if q_image.height() > self.MAX_PREVIEW_HEIGHT_PX:
            # Page-sized labels (e.g. 4x6" at 203 dpi) are too big to show 1:1
            q_image = q_image.scaledToHeight(
                self.MAX_PREVIEW_HEIGHT_PX,
                Qt.TransformationMode.SmoothTransformation,
            )
        self.setPixmap(q_image)
        self.adjustSize()
