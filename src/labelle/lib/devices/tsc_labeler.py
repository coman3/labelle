"""Support for TSC desktop label printers (e.g. TA210), which speak TSPL/TSPL2.

Supports die-cut labels of a fixed size (such as 4x6" shipping labels),
continuous roll media, and fabric/satin ribbon (with an ink ribbon, in
thermal-transfer mode). Each label is sent as a single TSPL ``BITMAP``.

Reference: TSPL/TSPL2 Programming Language manual, TSC Auto ID Technology.
"""

from __future__ import annotations

import dataclasses
import logging
import math
import time
from dataclasses import dataclass
from enum import Enum

from PIL import Image
from usb.core import NoBackendError, USBError, USBTimeoutError

from labelle.lib.constants import MM_PER_INCH, TSC_DPI
from labelle.lib.devices.finishing import (
    CutMode,
    Cutter,
    Finishing,
)
from labelle.lib.devices.labeler import (
    CancelCallback,
    Labeler,
    LabelerPrintError,
    PageSetup,
    PrintCancelledError,
    ProgressCallback,
)
from labelle.lib.devices.usb_device import UsbDevice, UsbDeviceError

LOG = logging.getLogger(__name__)
POSSIBLE_USB_ERRORS = (UsbDeviceError, NoBackendError, USBError)

ESC = b"\x1b"
CRLF = b"\r\n"

# Bits of the response to the <ESC>!? status query
STATUS_FLAGS = {
    0x01: "print head is open",
    0x02: "paper jam",
    0x04: "out of paper",
    0x08: "out of ribbon",
    0x10: "printer is paused",
    0x40: "cover is open",
    0x80: "printer error",
}
STATUS_PRINTING = 0x20


class TscLabelerPrintError(LabelerPrintError):
    pass


def describe_status(status: int | None) -> str:
    if status is None:
        return "no response"
    problems = [msg for bit, msg in STATUS_FLAGS.items() if status & bit]
    if problems:
        return ", ".join(problems)
    return "printing" if status & STATUS_PRINTING else "ready"


class Orientation(str, Enum):
    #: Content runs along the label's length (the feed direction)
    LANDSCAPE = "landscape"
    #: Content runs across the label's width (the print head)
    PORTRAIT = "portrait"


class MediaKind(str, Enum):
    #: Labels separated by gaps, detected by the gap sensor
    DIE_CUT = "die-cut"
    #: Gapless roll (labels, tags, fabric ribbon); the length is up to us
    CONTINUOUS = "continuous"


@dataclass(frozen=True)
class TscMediaSize:
    key: str
    name: str
    #: Size across the print head
    width_mm: float
    #: Size along the feed direction (for continuous media: a default length)
    length_mm: float
    kind: MediaKind = MediaKind.DIE_CUT
    #: Gap between die-cut labels
    gap_mm: float = 3.0
    #: True: needs an ink ribbon (thermal transfer); None: use the printer setting
    thermal_transfer: bool | None = None

    @property
    def is_continuous(self) -> bool:
        return self.kind == MediaKind.CONTINUOUS


@dataclass(frozen=True)
class TscMedia:
    size: TscMediaSize
    orientation: Orientation = Orientation.LANDSCAPE

    @property
    def name(self) -> str:
        if self.size.is_continuous:
            return self.size.name
        return f"{self.size.name} - {self.orientation.value}"


def _inches(
    key: str, width_in: float, length_in: float, note: str = ""
) -> TscMediaSize:
    name = f"{width_in:g}x{length_in:g} in{note}"
    return TscMediaSize(key, name, width_in * MM_PER_INCH, length_in * MM_PER_INCH)


def _roll(key: str, name: str, width_mm: float, ribbon: bool = False) -> TscMediaSize:
    return TscMediaSize(
        key,
        name,
        width_mm,
        length_mm=100.0,
        kind=MediaKind.CONTINUOUS,
        thermal_transfer=True if ribbon else None,
    )


TSC_MEDIA_SIZES: tuple[TscMediaSize, ...] = (
    _inches("4x6in", 4, 6, " shipping"),
    TscMediaSize("100x150mm", "100x150 mm shipping", 100, 150),
    _inches("4x4in", 4, 4),
    _inches("4x3in", 4, 3),
    _inches("4x2in", 4, 2),
    _inches("3x2in", 3, 2),
    _inches("2x1in", 2, 1),
    _roll("roll-4in", "Continuous roll 4 in (102 mm)", 4 * MM_PER_INCH),
    _roll("roll-3in", "Continuous roll 3 in (76 mm)", 3 * MM_PER_INCH),
    _roll("roll-2in", "Continuous roll 2 in (51 mm)", 2 * MM_PER_INCH),
    _roll("ribbon-100mm", "Satin ribbon 100 mm", 100, ribbon=True),
    _roll("ribbon-75mm", "Satin ribbon 75 mm", 75, ribbon=True),
    _roll("ribbon-50mm", "Satin ribbon 50 mm", 50, ribbon=True),
    _roll("ribbon-38mm", "Satin ribbon 38 mm", 38, ribbon=True),
    _roll("ribbon-25mm", "Satin ribbon 25 mm", 25, ribbon=True),
    _roll("ribbon-15mm", "Satin ribbon 15 mm", 15, ribbon=True),
)
DEFAULT_TSC_MEDIA_SIZE = TSC_MEDIA_SIZES[0]


def find_media_size(key: str) -> TscMediaSize:
    for size in TSC_MEDIA_SIZES:
        if size.key == key.lower():
            return size
    valid = ", ".join(size.key for size in TSC_MEDIA_SIZES)
    raise ValueError(f"Unknown media size {key!r}. Valid sizes: {valid}")


class TscConnection:
    """Low-level TSPL communication over the USB printer interface."""

    WRITE_TIMEOUT_MS = 30_000

    def __init__(self, device: UsbDevice):
        if device.devout is None or device.devin is None:
            raise UsbDeviceError("Device is not set up")
        self._devout = device.devout
        self._devin = device.devin

    def _read(self, timeout_ms: int) -> bytes:
        try:
            return bytes(self._devin.read(512, timeout=timeout_ms))
        except USBTimeoutError:
            return b""

    def _drain(self) -> None:
        """Discard stale responses, so that replies line up with queries."""
        for _ in range(16):
            if not self._read(timeout_ms=50):
                return

    def write(self, data: bytes) -> None:
        self._devout.write(data, timeout=self.WRITE_TIMEOUT_MS)

    def command(self, *lines: str) -> None:
        self.write(b"".join(line.encode() + CRLF for line in lines))

    def status(self) -> int | None:
        """Return the printer status byte, or None if the printer didn't answer."""
        self._drain()
        self.write(ESC + b"!?")
        response = self._read(timeout_ms=1500)
        return response[0] if response else None

    def get_setting(self, name: str) -> str | None:
        """Read a TSPL configuration value, e.g. "PAPER WIDTH" (in dots)."""
        self._drain()
        self.write(f'OUT GETSETTING$("CONFIG","TSPL","{name}")'.encode() + CRLF)
        response = b""
        for _ in range(8):
            chunk = self._read(timeout_ms=1000)
            if not chunk:
                break
            response += chunk
            if CRLF in response:
                break
        text = response.split(CRLF)[0].decode("ascii", errors="replace").strip()
        return text or None


class TscPrinterControl:
    """Printer operations offered to host-driven cutters (see PrinterControl)."""

    POLL_S = 0.15

    def __init__(self, connection: TscConnection, dpi: float):
        self._connection = connection
        self.dpi = dpi

    def wait_until_idle(self, timeout_s: float = 120.0) -> None:
        # Give the printer a moment to start on data it has just received
        time.sleep(0.3)
        deadline = time.monotonic() + timeout_s
        idle_polls = 0
        while idle_polls < 2:
            if time.monotonic() > deadline:
                raise TscLabelerPrintError("Timed out waiting for the printer")
            status = self._connection.status()
            if status is not None and status & ~STATUS_PRINTING:
                raise TscLabelerPrintError(f"Printer error: {describe_status(status)}")
            printing = status is not None and bool(status & STATUS_PRINTING)
            idle_polls = 0 if printing else idle_polls + 1
            time.sleep(self.POLL_S)

    def feed_dots(self, dots: int) -> None:
        self._connection.command(f"FEED {dots}")

    def backfeed_dots(self, dots: int) -> None:
        self._connection.command(f"BACKFEED {dots}")


class TscLabeler(Labeler):
    dpi = TSC_DPI

    #: Unprinted margin along the label edges in the classic editor, allowing
    #: for the label's side-to-side positioning tolerance.
    EDGE_MARGIN_MM = 3.0
    #: Guide shown in the canvas editor
    SAFE_MARGIN_MM = 2.0
    MINIMUM_HORIZONTAL_MARGIN_MM = 3.0
    MIN_DENSITY = 0
    MAX_DENSITY = 15
    #: TA210 maximum print length
    MAX_LENGTH_MM = 2286.0

    _media: TscMedia
    _media_sizes: list[TscMediaSize]

    def __init__(
        self,
        media: TscMedia | None = None,
        device: UsbDevice | None = None,
        speed: float | None = None,
        density: int | None = None,
        thermal_transfer: bool | None = None,
        cutter: Cutter | None = None,
    ):
        """Create a TSC labeler.

        speed (inches/s), density (darkness, 0-15) and thermal_transfer (ink
        ribbon) override the printer's settings, which it remembers for later
        jobs. Slower speeds generally give sharper prints.
        """
        if density is not None and not (
            self.MIN_DENSITY <= density <= self.MAX_DENSITY
        ):
            raise ValueError(
                f"Density must be between {self.MIN_DENSITY} and {self.MAX_DENSITY}"
            )
        if speed is not None and speed <= 0:
            raise ValueError("Speed must be positive")
        self._media_sizes = list(TSC_MEDIA_SIZES)
        self._media = self._normalize(media or TscMedia(DEFAULT_TSC_MEDIA_SIZE))
        self._device = device
        self._detected_media_for: str | None = None
        self.speed = speed
        self.density = density
        self.thermal_transfer = thermal_transfer
        self.cutter = cutter

    # --- Geometry ---

    def _mm_to_dots(self, mm: float) -> int:
        # The epsilon guards against e.g. 101.6 mm -> 811.9999 dots
        return math.floor(mm * self.dpi / MM_PER_INCH + 1e-6)

    def _dots_to_mm(self, dots: int) -> float:
        return dots * MM_PER_INCH / self.dpi

    @property
    def _across_head_px(self) -> int:
        return self._mm_to_dots(self._media.size.width_mm)

    @property
    def _along_feed_px(self) -> int:
        return self._mm_to_dots(self._media.size.length_mm)

    @property
    def _edge_margin_px(self) -> int:
        return self._mm_to_dots(self.EDGE_MARGIN_MM)

    @property
    def _is_landscape(self) -> bool:
        return self._media.orientation == Orientation.LANDSCAPE

    @property
    def height_px(self) -> int:
        full = self._across_head_px if self._is_landscape else self._along_feed_px
        return full - 2 * self._edge_margin_px

    @property
    def fixed_length_px(self) -> int | None:
        if self._media.size.is_continuous:
            return None
        return self._along_feed_px if self._is_landscape else self._across_head_px

    @property
    def labeler_margin_px(self) -> tuple[float, float]:
        return (0, self._edge_margin_px)

    @property
    def minimum_horizontal_margin_mm(self) -> float:
        return self.MINIMUM_HORIZONTAL_MARGIN_MM

    def page_setup(self) -> PageSetup:
        size = self._media.size
        safe = self._mm_to_dots(self.SAFE_MARGIN_MM)
        if size.is_continuous:
            return PageSetup(
                dpi=self.dpi,
                height_px=self._across_head_px,
                width_px=None,
                feed_along_x=True,
                safe_margin_px=(0, safe, 0, safe),
                description=size.name,
            )
        if self._is_landscape:
            width, height = self._along_feed_px, self._across_head_px
        else:
            width, height = self._across_head_px, self._along_feed_px
        return PageSetup(
            dpi=self.dpi,
            height_px=height,
            width_px=width,
            feed_along_x=self._is_landscape,
            safe_margin_px=(safe, safe, safe, safe),
            corner_radius_px=self._mm_to_dots(2.0),
            description=self._media.name,
        )

    # --- Media ---

    @staticmethod
    def _normalize(media: TscMedia) -> TscMedia:
        # Content on roll media always runs along the roll
        if media.size.is_continuous and media.orientation != Orientation.LANDSCAPE:
            return TscMedia(media.size, Orientation.LANDSCAPE)
        return media

    @property
    def media_options(self) -> list[tuple[str, TscMedia]]:
        options = []
        for size in self._media_sizes:
            orientations = (
                [Orientation.LANDSCAPE] if size.is_continuous else list(Orientation)
            )
            for orientation in orientations:
                media = TscMedia(size, orientation)
                options.append((media.name, media))
        return options

    @property
    def media(self) -> TscMedia:
        return self._media

    @media.setter
    def media(self, value: TscMedia) -> None:
        self._media = self._normalize(value)

    @property
    def effective_thermal_transfer(self) -> bool | None:
        if self.thermal_transfer is not None:
            return self.thermal_transfer
        return self._media.size.thermal_transfer

    def _detect_loaded_media(self, device: UsbDevice) -> None:
        self._detect_loaded_media_from(TscConnection(device))

    def _detect_loaded_media_from(self, connection: TscConnection) -> None:
        """Select the media the printer is configured for."""
        width = connection.get_setting("PAPER WIDTH")
        length = connection.get_setting("PAPER SIZE")
        gap = connection.get_setting("GAP SIZE")
        if not (width and length and width.isdigit() and length.isdigit()):
            LOG.debug(f"Could not read printer media size: {width!r} x {length!r}")
            return
        width_mm = self._dots_to_mm(int(width))
        length_mm = self._dots_to_mm(int(length))
        gap_mm = self._dots_to_mm(int(gap)) if gap and gap.isdigit() else None
        LOG.debug(
            f"Printer is configured for {width_mm:.1f} x {length_mm:.1f} mm, "
            f"gap {gap_mm} mm"
        )
        tolerance_mm = 1.5
        if gap_mm == 0:
            # Continuous media: match the roll width only
            for size in self._media_sizes:
                if size.is_continuous and abs(size.width_mm - width_mm) <= tolerance_mm:
                    self._media = TscMedia(size)
                    return
            size = TscMediaSize(
                key="loaded",
                name=f"Continuous roll {width_mm:.0f} mm (loaded)",
                width_mm=width_mm,
                length_mm=100.0,
                kind=MediaKind.CONTINUOUS,
            )
            self._media_sizes.insert(0, size)
            self._media = TscMedia(size)
            return
        for index, size in enumerate(self._media_sizes):
            if (
                not size.is_continuous
                and abs(size.width_mm - width_mm) <= tolerance_mm
                and abs(size.length_mm - length_mm) <= tolerance_mm
            ):
                if gap_mm is not None and abs(size.gap_mm - gap_mm) > 0.05:
                    # Keep the printer's calibrated gap for this size
                    size = dataclasses.replace(size, gap_mm=gap_mm)
                    self._media_sizes[index] = size
                break
        else:
            size = TscMediaSize(
                key="loaded",
                name=f"{width_mm:.0f}x{length_mm:.0f} mm (loaded)",
                width_mm=width_mm,
                length_mm=length_mm,
                gap_mm=gap_mm if gap_mm is not None else 3.0,
            )
            self._media_sizes.insert(0, size)
        self._media = TscMedia(size, self._media.orientation)

    # --- Device ---

    @property
    def device(self) -> UsbDevice | None:
        return self._device

    @device.setter
    def device(self, device: UsbDevice | None) -> None:
        usable = device is not None
        if device is not None:
            try:
                device.setup()
                if self._detected_media_for != device.hash:
                    self._detected_media_for = device.hash
                    self._detect_loaded_media(device)
            except POSSIBLE_USB_ERRORS as e:
                LOG.error(e)
                usable = False
            finally:
                self._release(device)
        self._device = device if usable else None

    @staticmethod
    def _release(device: UsbDevice | None) -> None:
        if device is None:
            return
        try:
            device.dispose()
            device.reattach_kernel_driver()
        except POSSIBLE_USB_ERRORS as e:
            LOG.debug(f"Failed to release device: {e}")

    def query_status(self) -> str:
        """Return a human-readable printer status. Never prints anything."""
        device = self._device
        if device is None:
            return "No printer"
        try:
            device.setup()
            return describe_status(TscConnection(device).status())
        except POSSIBLE_USB_ERRORS as e:
            return f"Error: {e}"
        finally:
            self._release(device)

    # --- Print jobs ---

    @property
    def supports_finishing(self) -> bool:
        return True

    def page_to_raster(self, page: Image.Image) -> Image.Image:
        """Turn a page (see page_setup) into rows that span the print head."""
        if self.page_setup().feed_along_x:
            raster = page.transpose(Image.Transpose.ROTATE_270)
        else:
            raster = page
        if raster.width != self._across_head_px:
            fitted = Image.new("1", (self._across_head_px, raster.height), 0)
            fitted.paste(raster, (0, 0))
            raster = fitted
        return raster.convert("1")

    def build_raster_job(
        self,
        raster: Image.Image,
        copies: int = 1,
        extra_setup: list[str] | None = None,
    ) -> bytes:
        """Build the TSPL commands which print a raster (rows span the head)."""
        size = self._media.size
        if size.is_continuous:
            length_mm = self._dots_to_mm(raster.height)
            if length_mm > self.MAX_LENGTH_MM:
                raise TscLabelerPrintError(
                    f"Label is {length_mm:.0f} mm long; the maximum is "
                    f"{self.MAX_LENGTH_MM:.0f} mm"
                )
            gap = "GAP 0 mm,0 mm"
        else:
            length_mm = size.length_mm
            gap = f"GAP {size.gap_mm:.2f} mm,0 mm"
        lines = [f"SIZE {size.width_mm:.2f} mm,{length_mm:.2f} mm", gap]
        if self.speed is not None:
            lines.append(f"SPEED {self.speed:g}")
        if self.density is not None:
            lines.append(f"DENSITY {self.density}")
        transfer = self.effective_thermal_transfer
        if transfer is not None:
            lines.append(f"SET RIBBON {'ON' if transfer else 'OFF'}")
        lines.extend(extra_setup or [])
        lines.append("CLS")
        width_bytes = math.ceil(raster.width / 8)
        # In TSPL bitmaps, 0 bits are printed and 1 bits are left blank
        data = bytes(b ^ 0xFF for b in raster.tobytes())
        return (
            b"".join(line.encode() + CRLF for line in lines)
            + f"BITMAP 0,0,{width_bytes},{raster.height},0,".encode()
            + data
            + CRLF
            + f"PRINT {copies},1".encode()
            + CRLF
        )

    def _classic_page(self, bitmap: Image.Image) -> Image.Image:
        """Embed a classic-editor bitmap (which excludes edge margins) in a page."""
        edge = self._edge_margin_px
        page = Image.new("1", (bitmap.width, bitmap.height + 2 * edge), 0)
        page.paste(bitmap, (0, edge))
        return page

    def build_print_job(self, bitmap: Image.Image) -> bytes:
        """Build the TSPL job for a classic-editor label bitmap."""
        return self.build_raster_job(self.page_to_raster(self._classic_page(bitmap)))

    def _segments(self, raster: Image.Image, finishing: Finishing) -> list[Image.Image]:
        """Split roll media into pieces when cutting every X mm."""
        if not (
            self._media.size.is_continuous and finishing.cut_mode == CutMode.EVERY_X_MM
        ):
            return [raster]
        step = max(1, self._mm_to_dots(finishing.every_mm))
        return [
            raster.crop((0, top, raster.width, min(top + step, raster.height)))
            for top in range(0, raster.height, step)
        ]

    @staticmethod
    def _check_status(status: int | None) -> None:
        if status is None:
            LOG.debug("Printer did not report its status; printing anyway")
            return
        problems = [msg for bit, msg in STATUS_FLAGS.items() if status & bit]
        if problems:
            raise TscLabelerPrintError(f"Printer not ready: {', '.join(problems)}")
        if status & STATUS_PRINTING:
            LOG.debug("Printer is busy printing; the label will be queued")

    def print(self, bitmap: Image.Image) -> None:
        self.print_page(self._classic_page(bitmap))

    def print_page(
        self,
        page: Image.Image,
        copies: int = 1,
        finishing: Finishing | None = None,
        progress: ProgressCallback | None = None,
        cancelled: CancelCallback | None = None,
    ) -> None:
        device = self._device
        if device is None:
            raise TscLabelerPrintError("No printer selected")
        if copies < 1:
            raise TscLabelerPrintError("Copies must be at least 1")
        finishing = finishing or Finishing()
        cutter = self.cutter if finishing.cut_mode != CutMode.NONE else None
        if finishing.cut_mode != CutMode.NONE and cutter is None:
            raise TscLabelerPrintError("Cutting was requested, but no cutter is set up")
        segments = self._segments(self.page_to_raster(page), finishing)
        printer_setup = cutter.printer_setup(finishing) if cutter else []
        host_cuts = cutter is not None and cutter.host_driven
        labels = [segment for _ in range(copies) for segment in segments]
        total = len(labels)

        def report(done: int, message: str) -> None:
            if progress is not None:
                progress(done, total, message)

        try:
            device.setup()
            connection = TscConnection(device)
            self._check_status(connection.status())
            if len(segments) == 1 and not host_cuts:
                # One job; the printer handles copies (and its own cutter)
                report(0, f"Sending {total} label(s)")
                connection.write(
                    self.build_raster_job(segments[0], copies, printer_setup)
                )
                report(total, "Sent")
                return
            control = TscPrinterControl(connection, self.dpi)
            for index, raster in enumerate(labels):
                if cancelled is not None and cancelled():
                    raise PrintCancelledError()
                report(index, f"Printing label {index + 1} of {total}")
                connection.write(self.build_raster_job(raster, 1, printer_setup))
                if host_cuts and finishing.cut_after(index, total):
                    assert cutter is not None
                    report(index + 1, f"Cutting after label {index + 1}")
                    cutter.cut(control)
            report(total, "Done")
        except POSSIBLE_USB_ERRORS as e:
            raise TscLabelerPrintError(str(e)) from e
        finally:
            close = getattr(cutter, "close", None)
            if close is not None:
                close()
            self._release(device)
