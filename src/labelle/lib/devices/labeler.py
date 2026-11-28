"""Printer-agnostic interface shared by all supported label printers.

Labelle renders a label as a 1-bit bitmap whose height is fixed by the printer and
media (``height_px``) and whose width is the length of the label. Tape printers
(Dymo) grow the label length with the content, while page printers (TSC) have a
fixed label length, given by ``fixed_length_px``.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from PIL import Image

from labelle.lib.constants import MM_PER_INCH
from labelle.lib.devices.finishing import Finishing
from labelle.lib.devices.usb_device import UsbDevice

#: Called with (labels done, labels total, message) while printing
ProgressCallback = Callable[[int, int, str], None]
#: Returns True when the user wants to stop printing
CancelCallback = Callable[[], bool]


class LabelerPrintError(Exception):
    def __init__(self, error: str):
        msg = f"Print error: {error}"
        super().__init__(msg)


class PrintCancelledError(LabelerPrintError):
    def __init__(self) -> None:
        super().__init__("Cancelled")


@dataclass(frozen=True)
class PageSetup:
    """The label page as seen in the editor, in printer dots.

    The page's x axis runs left to right and y top to bottom. ``feed_along_x``
    tells whether x is the direction the media moves through the printer (as
    for tape and roll media), or whether rows of the page span the print head.
    """

    dpi: float
    height_px: int
    #: None for roll media and tape, whose length follows the content
    width_px: int | None
    feed_along_x: bool
    #: Recommended blank border (left, top, right, bottom), shown as a guide
    safe_margin_px: tuple[int, int, int, int] = (0, 0, 0, 0)
    #: Visual hint for die-cut labels
    corner_radius_px: int = 0
    description: str = ""

    def px_to_mm(self, px: float) -> float:
        return px * MM_PER_INCH / self.dpi

    @property
    def height_mm(self) -> float:
        return self.px_to_mm(self.height_px)

    @property
    def width_mm(self) -> float | None:
        return None if self.width_px is None else self.px_to_mm(self.width_px)

    @property
    def is_roll(self) -> bool:
        return self.width_px is None


class Labeler(ABC):
    _device: UsbDevice | None

    #: Print resolution in dots per inch
    dpi: float

    @property
    @abstractmethod
    def media_options(self) -> list[tuple[str, Any]]:
        """Return the selectable media, as (display name, media value) pairs."""

    @property
    @abstractmethod
    def media(self) -> Any:
        """Return the currently selected media value."""

    @media.setter
    @abstractmethod
    def media(self, value: Any) -> None: ...

    @property
    @abstractmethod
    def height_px(self) -> int:
        """Return the printable height of the label payload, in pixels."""

    @property
    @abstractmethod
    def minimum_horizontal_margin_mm(self) -> float: ...

    @property
    @abstractmethod
    def labeler_margin_px(self) -> tuple[float, float]:
        """Return the (horizontal, vertical) margins imposed by the hardware."""

    @property
    def fixed_length_px(self) -> int | None:
        """Return the label length if fixed by the media, or None if it is free."""
        return None

    @property
    def shrink_to_fit(self) -> bool:
        """Whether content should be shrunk to fit a fixed-length label."""
        return self.fixed_length_px is not None

    @property
    def device(self) -> UsbDevice | None:
        return self._device

    @device.setter
    @abstractmethod
    def device(self, device: UsbDevice | None) -> None: ...

    @property
    def is_ready(self) -> bool:
        return self.device is not None

    @abstractmethod
    def print(self, bitmap: Image.Image) -> None:
        """Print a 1-bit label bitmap, in which pixels equal to 1 are burned."""

    # --- Page-based printing, used by the canvas editor ---

    @abstractmethod
    def page_setup(self) -> PageSetup:
        """Describe the page for the currently selected media."""

    @abstractmethod
    def print_page(
        self,
        page: Image.Image,
        copies: int = 1,
        finishing: Finishing | None = None,
        progress: ProgressCallback | None = None,
        cancelled: CancelCallback | None = None,
    ) -> None:
        """Print a full page bitmap (see page_setup), in which 1 is burned."""

    @property
    def supports_finishing(self) -> bool:
        """Whether cut options are honoured (Dymo printers always cut)."""
        return False
