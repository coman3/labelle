"""Finishing: what happens to the media after printing (tear off, or cut).

Cutters are pluggable:

* ``TscCutterModule``: TSC's optional cutter, driven by the printer itself
  (``SET CUTTER``).
* ``SerialCutter``: any external cutter controlled over a serial port. Labelle
  waits for the printer to finish, feeds the cut line to the blade, sends the
  configured command, waits for an acknowledgement, and feeds back.
"""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any, Protocol

LOG = logging.getLogger(__name__)


class CutterError(RuntimeError):
    pass


class CutMode(str, Enum):
    #: No cutting: tear off at the tear bar
    NONE = "none"
    #: Cut after every N labels (N = 1 cuts each label)
    EVERY_N_LABELS = "every-n-labels"
    #: Cut once, after the last label of the job
    END_OF_JOB = "end-of-job"
    #: Roll media: cut the printed strip into pieces of a fixed length
    EVERY_X_MM = "every-x-mm"


CUT_MODE_NAMES = {
    CutMode.NONE: "Don't cut (tear off)",
    CutMode.EVERY_N_LABELS: "Cut every N labels",
    CutMode.END_OF_JOB: "Cut at end of job",
    CutMode.EVERY_X_MM: "Cut roll every X mm",
}


@dataclass
class Finishing:
    cut_mode: CutMode = CutMode.NONE
    every_n: int = 1
    every_mm: float = 100.0

    def __post_init__(self) -> None:
        self.cut_mode = CutMode(self.cut_mode)
        if self.every_n < 1:
            raise ValueError("every_n must be at least 1")
        if self.every_mm <= 0:
            raise ValueError("every_mm must be positive")

    def cut_after(self, index: int, total: int) -> bool:
        """Whether to cut after label number `index` (0-based) of `total`."""
        if self.cut_mode == CutMode.NONE:
            return False
        if self.cut_mode == CutMode.END_OF_JOB:
            return index == total - 1
        if self.cut_mode == CutMode.EVERY_N_LABELS:
            return (index + 1) % self.every_n == 0 or index == total - 1
        return True  # EVERY_X_MM: each segment is cut off


class PrinterControl(Protocol):
    """What a cutter may ask of the printer while finishing."""

    dpi: float

    def wait_until_idle(self, timeout_s: float = 120.0) -> None: ...

    def feed_dots(self, dots: int) -> None: ...

    def backfeed_dots(self, dots: int) -> None: ...


class Cutter(ABC):
    KIND: str = ""
    DISPLAY_NAME: str = ""
    #: True if labelle triggers each cut; False if the printer cuts by itself
    host_driven: bool = False

    def printer_setup(self, finishing: Finishing) -> list[str]:
        """TSPL commands, sent before each print job, to configure cutting."""
        return []

    def cut(self, printer: PrinterControl) -> None:
        """Perform one cut (host-driven cutters only)."""
        raise NotImplementedError

    def test_cut(self) -> None:
        """Trigger one cut without touching the printer, to test the wiring."""
        raise NotImplementedError

    @abstractmethod
    def to_dict(self) -> dict[str, Any]: ...


class TscCutterModule(Cutter):
    """TSC's optional guillotine cutter, which the printer drives itself."""

    KIND = "tsc"
    DISPLAY_NAME = "TSC cutter module"
    host_driven = False

    def printer_setup(self, finishing: Finishing) -> list[str]:
        if finishing.cut_mode == CutMode.NONE:
            return ["SET CUTTER OFF"]
        if finishing.cut_mode == CutMode.END_OF_JOB:
            return ["SET CUTTER BATCH"]
        if finishing.cut_mode == CutMode.EVERY_N_LABELS:
            return [f"SET CUTTER {finishing.every_n}"]
        return ["SET CUTTER 1"]  # EVERY_X_MM: each segment is printed as a label

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.KIND}


def decode_escapes(text: str) -> bytes:
    r"""Turn a command like "CUT\r\n" or "\x1bC" into bytes."""
    return text.encode("latin-1").decode("unicode_escape").encode("latin-1")


@dataclass
class SerialCutterConfig:
    port: str = "/dev/ttyUSB0"
    baudrate: int = 9600
    #: Sent to trigger one cut. Escapes such as \r, \n and \x1b are supported.
    cut_command: str = r"CUT\n"
    #: If set, wait until the cutter replies with this text before continuing
    ack: str = ""
    ack_timeout_s: float = 5.0
    #: Extra wait after the cut command (or the acknowledgement)
    settle_s: float = 0.3
    #: Distance from where the printer stops (tear bar) to the blade
    offset_mm: float = 0.0
    #: Pull the media back by offset_mm after cutting, so no label is wasted
    backfeed: bool = True
    #: Open the port fresh for every cut (works best with flaky USB adapters)
    reopen_per_cut: bool = False


class SerialCutter(Cutter):
    KIND = "serial"
    DISPLAY_NAME = "External serial cutter"
    host_driven = True

    def __init__(self, config: SerialCutterConfig | None = None):
        self.config = config or SerialCutterConfig()
        self._serial: Any = None

    def _open(self) -> Any:
        try:
            import serial  # pyserial
        except ImportError as e:  # pragma: no cover
            raise CutterError("pyserial is required for serial cutters") from e
        try:
            return serial.Serial(
                self.config.port, self.config.baudrate, timeout=0.1, write_timeout=2
            )
        except (serial.SerialException, OSError) as e:
            raise CutterError(f"Cannot open {self.config.port}: {e}") from e

    def _port(self) -> Any:
        if self._serial is None or self.config.reopen_per_cut:
            self.close()
            self._serial = self._open()
        return self._serial

    def close(self) -> None:
        if self._serial is not None:
            try:
                self._serial.close()
            finally:
                self._serial = None

    def _trigger(self) -> None:
        port = self._port()
        command = decode_escapes(self.config.cut_command)
        LOG.debug(f"Cutter <- {command!r}")
        port.reset_input_buffer()
        port.write(command)
        port.flush()
        if self.config.ack:
            expected = decode_escapes(self.config.ack)
            received = b""
            deadline = time.monotonic() + self.config.ack_timeout_s
            while expected not in received:
                if time.monotonic() > deadline:
                    raise CutterError(
                        f"Cutter did not acknowledge (expected {self.config.ack!r}, "
                        f"got {received!r})"
                    )
                received += port.read(64)
            LOG.debug(f"Cutter -> {received!r}")
        time.sleep(self.config.settle_s)
        if self.config.reopen_per_cut:
            self.close()

    def cut(self, printer: PrinterControl) -> None:
        printer.wait_until_idle()
        offset_dots = round(self.config.offset_mm * printer.dpi / 25.4)
        if offset_dots > 0:
            printer.feed_dots(offset_dots)
            printer.wait_until_idle()
        self._trigger()
        if offset_dots > 0 and self.config.backfeed:
            printer.backfeed_dots(offset_dots)
            printer.wait_until_idle()

    def test_cut(self) -> None:
        try:
            self._trigger()
        finally:
            self.close()

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.KIND, **asdict(self.config)}


def cutter_from_dict(data: dict[str, Any] | None) -> Cutter | None:
    if not data:
        return None
    kind = data.get("kind")
    if kind == TscCutterModule.KIND:
        return TscCutterModule()
    if kind == SerialCutter.KIND:
        known = SerialCutterConfig.__dataclass_fields__
        config = SerialCutterConfig(**{k: v for k, v in data.items() if k in known})
        return SerialCutter(config)
    raise ValueError(f"Unknown cutter kind {kind!r}")
