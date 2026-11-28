"""Resolution-independent label documents, as edited by the canvas editor.

A document is a page with freely positioned elements. All geometry is in
millimetres, so the same document can be printed on printers with different
resolutions. Documents are saved as JSON (``*.labelle.json``).

Page axes: x runs left to right, y top to bottom, as the label is viewed in the
editor. How the page maps onto the printer is decided by the printer's
``PageSetup`` (see ``labelle.lib.devices.labeler``).
"""

from __future__ import annotations

import base64
import copy
import json
import uuid
from dataclasses import asdict, dataclass, field, fields
from enum import Enum
from pathlib import Path
from typing import Any, ClassVar

DOCUMENT_FORMAT_VERSION = 1
DOCUMENT_SUFFIX = ".labelle.json"


class DocumentError(ValueError):
    pass


class HAlign(str, Enum):
    LEFT = "left"
    CENTER = "center"
    RIGHT = "right"


class VAlign(str, Enum):
    TOP = "top"
    MIDDLE = "middle"
    BOTTOM = "bottom"


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


@dataclass
class Element:
    """Base class of everything placed on a label. Geometry is in mm."""

    TYPE: ClassVar[str] = ""
    DISPLAY_NAME: ClassVar[str] = ""

    x_mm: float = 0.0
    y_mm: float = 0.0
    w_mm: float = 20.0
    h_mm: float = 10.0
    #: Clockwise rotation of the content within its box: 0, 90, 180 or 270
    rotation: int = 0
    #: White on black
    invert: bool = False
    locked: bool = False
    id: str = field(default_factory=_new_id)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["type"] = self.TYPE
        for key, value in data.items():
            if isinstance(value, Enum):
                data[key] = value.value
        return data

    @classmethod
    def _from_dict(cls, data: dict[str, Any]) -> Element:
        known = {f.name: f for f in fields(cls)}
        kwargs = {}
        for key, value in data.items():
            if key in known:
                kwargs[key] = value
        element = cls(**kwargs)
        element._coerce()
        return element

    def _coerce(self) -> None:
        """Convert JSON values back into their proper types."""
        if self.rotation not in (0, 90, 180, 270):
            raise DocumentError(f"Invalid rotation {self.rotation}")

    def clone(self, new_id: bool = True) -> Element:
        twin = copy.deepcopy(self)
        if new_id:
            twin.id = _new_id()
        return twin

    @property
    def summary(self) -> str:
        return self.DISPLAY_NAME


@dataclass
class TextElement(Element):
    TYPE: ClassVar[str] = "text"
    DISPLAY_NAME: ClassVar[str] = "Text"

    text: str = "Text"
    #: A labelle font style (regular, bold, italic, narrow), a font name, or a path
    font: str = "regular"
    #: Font size in points, or None to fit the text to its box
    size_pt: float | None = None
    align: HAlign = HAlign.LEFT
    valign: VAlign = VAlign.MIDDLE
    line_spacing: float = 1.1

    def _coerce(self) -> None:
        super()._coerce()
        self.align = HAlign(self.align)
        self.valign = VAlign(self.valign)

    @property
    def summary(self) -> str:
        first_line = self.text.splitlines()[0] if self.text else ""
        return f"Text: {first_line[:24]}"


@dataclass
class QrElement(Element):
    TYPE: ClassVar[str] = "qr"
    DISPLAY_NAME: ClassVar[str] = "QR code"

    data: str = "https://github.com/labelle-org/labelle"
    #: Error correction level: L, M, Q or H
    error_correction: str = "M"
    #: Quiet zone (white border) in modules, part of the box
    quiet_zone: int = 1

    def _coerce(self) -> None:
        super()._coerce()
        if self.error_correction not in ("L", "M", "Q", "H"):
            raise DocumentError(f"Invalid QR error correction {self.error_correction}")

    @property
    def summary(self) -> str:
        return f"QR: {self.data[:24]}"


@dataclass
class BarcodeElement(Element):
    TYPE: ClassVar[str] = "barcode"
    DISPLAY_NAME: ClassVar[str] = "Barcode"

    data: str = "LABELLE-0001"
    #: A python-barcode symbology, e.g. code128, ean13
    symbology: str = "code128"
    show_text: bool = True
    #: Include the quiet zone (10 modules each side) inside the box
    quiet_zone: bool = True

    @property
    def summary(self) -> str:
        return f"Barcode: {self.data[:24]}"


@dataclass
class ImageElement(Element):
    TYPE: ClassVar[str] = "image"
    DISPLAY_NAME: ClassVar[str] = "Image"

    #: The image file contents, base64 encoded, so documents are self-contained
    data_b64: str = ""
    filename: str = ""
    #: Floyd-Steinberg dithering for photos; otherwise a plain threshold
    dither: bool = True
    threshold: int = 128
    keep_aspect: bool = True

    @classmethod
    def from_file(cls, path: str | Path, **kwargs: Any) -> ImageElement:
        path = Path(path)
        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        return cls(data_b64=encoded, filename=path.name, **kwargs)

    @property
    def image_bytes(self) -> bytes:
        return base64.b64decode(self.data_b64) if self.data_b64 else b""

    @property
    def summary(self) -> str:
        return f"Image: {self.filename or '(none)'}"


class ShapeKind(str, Enum):
    RECTANGLE = "rectangle"
    ELLIPSE = "ellipse"
    LINE = "line"


@dataclass
class ShapeElement(Element):
    TYPE: ClassVar[str] = "shape"
    DISPLAY_NAME: ClassVar[str] = "Shape"

    kind: ShapeKind = ShapeKind.RECTANGLE
    stroke_mm: float = 0.5
    fill: bool = False
    corner_radius_mm: float = 0.0

    def _coerce(self) -> None:
        super()._coerce()
        self.kind = ShapeKind(self.kind)

    @property
    def summary(self) -> str:
        return self.kind.value.capitalize()


ELEMENT_TYPES: dict[str, type[Element]] = {
    cls.TYPE: cls
    for cls in (TextElement, QrElement, BarcodeElement, ImageElement, ShapeElement)
}


def element_from_dict(data: dict[str, Any]) -> Element:
    type_name = data.get("type")
    if type_name not in ELEMENT_TYPES:
        raise DocumentError(f"Unknown element type {type_name!r}")
    return ELEMENT_TYPES[type_name]._from_dict(data)


@dataclass
class LabelDocument:
    """A label: a page of the given size with elements on it."""

    width_mm: float = 152.4
    height_mm: float = 101.6
    #: For roll media: the page length (width) follows the content
    auto_length: bool = False
    #: Blank space after the last element when auto_length is set
    end_margin_mm: float = 4.0
    elements: list[Element] = field(default_factory=list)
    #: Free-form hints for the editor, e.g. the media it was designed for
    meta: dict[str, Any] = field(default_factory=dict)

    MIN_LENGTH_MM: ClassVar[float] = 5.0

    # --- Geometry ---

    def content_extent_mm(self) -> float:
        """Return the right edge of the rightmost element."""
        return max((e.x_mm + e.w_mm for e in self.elements), default=0.0)

    def effective_width_mm(self) -> float:
        if not self.auto_length:
            return self.width_mm
        return max(self.MIN_LENGTH_MM, self.content_extent_mm() + self.end_margin_mm)

    def find(self, element_id: str) -> Element | None:
        return next((e for e in self.elements if e.id == element_id), None)

    # --- Serialization ---

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": "labelle-document",
            "version": DOCUMENT_FORMAT_VERSION,
            "width_mm": self.width_mm,
            "height_mm": self.height_mm,
            "auto_length": self.auto_length,
            "end_margin_mm": self.end_margin_mm,
            "meta": self.meta,
            "elements": [e.to_dict() for e in self.elements],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LabelDocument:
        if data.get("format") != "labelle-document":
            raise DocumentError("Not a labelle document")
        if data.get("version", 0) > DOCUMENT_FORMAT_VERSION:
            raise DocumentError(
                f"Document version {data.get('version')} is newer than supported"
            )
        return cls(
            width_mm=float(data["width_mm"]),
            height_mm=float(data["height_mm"]),
            auto_length=bool(data.get("auto_length", False)),
            end_margin_mm=float(data.get("end_margin_mm", 4.0)),
            meta=dict(data.get("meta", {})),
            elements=[element_from_dict(e) for e in data.get("elements", [])],
        )

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str) -> LabelDocument:
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise DocumentError(f"Invalid JSON: {e}") from e
        return cls.from_dict(data)

    def save(self, path: str | Path) -> None:
        Path(path).write_text(self.to_json(), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> LabelDocument:
        return cls.from_json(Path(path).read_text(encoding="utf-8"))

    def clone(self) -> LabelDocument:
        return LabelDocument.from_dict(self.to_dict())
