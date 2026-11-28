"""Starter templates, laid out relative to the page so they fit any media."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TypedDict

from labelle.lib.document import (
    BarcodeElement,
    Element,
    HAlign,
    LabelDocument,
    QrElement,
    ShapeElement,
    ShapeKind,
    TextElement,
    VAlign,
)


@dataclass(frozen=True)
class Template:
    key: str
    name: str
    description: str
    build: Callable[[float, float, bool], LabelDocument]
    #: Best suited to roll media (banners) or to labels
    for_roll: bool = False


class Box(TypedDict):
    x_mm: float
    y_mm: float
    w_mm: float
    h_mm: float


class _Frame:
    """Maps relative coordinates (0..1) inside the page's margins to mm."""

    def __init__(self, width: float, height: float, margin: float) -> None:
        self.x0, self.y0 = margin, margin
        self.w, self.h = width - 2 * margin, height - 2 * margin

    def box(self, x: float, y: float, w: float, h: float) -> Box:
        return {
            "x_mm": round(self.x0 + x * self.w, 2),
            "y_mm": round(self.y0 + y * self.h, 2),
            "w_mm": round(w * self.w, 2),
            "h_mm": round(h * self.h, 2),
        }


def _document(
    width: float, height: float, roll: bool, elements: list[Element]
) -> LabelDocument:
    document = LabelDocument(
        width_mm=width, height_mm=height, auto_length=roll, elements=elements
    )
    document.meta["roll"] = roll
    return document


def blank(width: float, height: float, roll: bool) -> LabelDocument:
    return _document(width, height, roll, [])


def shipping(width: float, height: float, roll: bool) -> LabelDocument:
    portrait = height >= width
    f = _Frame(width, height, max(2.5, min(width, height) * 0.04))
    rule = 0.4
    if portrait:
        elements: list[Element] = [
            TextElement(
                **f.box(0, 0, 0.62, 0.035), text="FROM", font="bold", valign=VAlign.TOP
            ),
            TextElement(
                **f.box(0, 0.04, 0.62, 0.12),
                text="Your Company\n1 Sender Street\nMelbourne VIC 3000",
                valign=VAlign.TOP,
            ),
            QrElement(
                **f.box(0.66, 0, 0.34, 0.2), data="https://example.com/track/0001"
            ),
            ShapeElement(
                **f.box(0, 0.215, 1, 0.006), kind=ShapeKind.LINE, stroke_mm=rule
            ),
            TextElement(
                **f.box(0, 0.235, 1, 0.04),
                text="SHIP TO",
                font="bold",
                valign=VAlign.TOP,
            ),
            TextElement(
                **f.box(0, 0.28, 1, 0.3),
                text="Jane Citizen\n42 Wallaby Way\nSydney NSW 2000\nAUSTRALIA",
                valign=VAlign.TOP,
            ),
            ShapeElement(
                **f.box(0, 0.6, 1, 0.006), kind=ShapeKind.LINE, stroke_mm=rule
            ),
            TextElement(
                **f.box(0, 0.62, 0.45, 0.07),
                text="PRIORITY",
                font="bold",
                invert=True,
                align=HAlign.CENTER,
            ),
            TextElement(
                **f.box(0.5, 0.62, 0.5, 0.07),
                text="1 of 1  ·  2.4 kg",
                align=HAlign.RIGHT,
            ),
            BarcodeElement(**f.box(0, 0.72, 1, 0.28), data="SHIP-000123456"),
        ]
    else:
        elements = [
            TextElement(
                **f.box(0, 0, 0.3, 0.07), text="SHIP TO", font="bold", valign=VAlign.TOP
            ),
            TextElement(
                **f.box(0, 0.09, 0.66, 0.5),
                text="Jane Citizen\n42 Wallaby Way\nSydney NSW 2000\nAUSTRALIA",
                valign=VAlign.TOP,
            ),
            QrElement(
                **f.box(0.72, 0, 0.28, 0.5), data="https://example.com/track/0001"
            ),
            ShapeElement(**f.box(0, 0.6, 1, 0.01), kind=ShapeKind.LINE, stroke_mm=rule),
            BarcodeElement(**f.box(0, 0.64, 0.7, 0.36), data="SHIP-000123456"),
            TextElement(
                **f.box(0.74, 0.66, 0.26, 0.14),
                text="PRIORITY",
                font="bold",
                invert=True,
                align=HAlign.CENTER,
            ),
            TextElement(
                **f.box(0.74, 0.84, 0.26, 0.16),
                text="From: Your Company\nMelbourne VIC",
                align=HAlign.CENTER,
            ),
        ]
    return _document(width, height, roll, elements)


def address(width: float, height: float, roll: bool) -> LabelDocument:
    f = _Frame(width, height, max(2, min(width, height) * 0.06))
    return _document(
        width,
        height,
        roll,
        [
            TextElement(
                **f.box(0, 0, 1, 0.3),
                text="Jane Citizen",
                font="bold",
                valign=VAlign.BOTTOM,
            ),
            TextElement(
                **f.box(0, 0.34, 1, 0.66),
                text="42 Wallaby Way\nSydney NSW 2000\nAUSTRALIA",
                valign=VAlign.TOP,
            ),
        ],
    )


def asset_tag(width: float, height: float, roll: bool) -> LabelDocument:
    f = _Frame(width, height, max(2, min(width, height) * 0.06))
    side = min(f.h, f.w * 0.4)
    q = side / f.w
    return _document(
        width,
        height,
        roll,
        [
            ShapeElement(
                x_mm=0.8,
                y_mm=0.8,
                w_mm=width - 1.6,
                h_mm=height - 1.6,
                stroke_mm=0.5,
                corner_radius_mm=2,
            ),
            QrElement(
                **f.box(0, 0, q, side / f.h), data="https://example.com/asset/A-0042"
            ),
            TextElement(
                **f.box(q + 0.05, 0, 0.95 - q, 0.3),
                text="PROPERTY OF",
                font="bold",
                valign=VAlign.TOP,
            ),
            TextElement(**f.box(q + 0.05, 0.32, 0.95 - q, 0.3), text="Your Company"),
            TextElement(
                **f.box(q + 0.05, 0.66, 0.95 - q, 0.34),
                text="A-0042",
                font="bold",
                invert=True,
                align=HAlign.CENTER,
            ),
        ],
    )


def price_tag(width: float, height: float, roll: bool) -> LabelDocument:
    f = _Frame(width, height, max(2, min(width, height) * 0.06))
    return _document(
        width,
        height,
        roll,
        [
            TextElement(
                **f.box(0, 0, 1, 0.22),
                text="Organic Coffee Beans 1 kg",
                valign=VAlign.TOP,
            ),
            TextElement(**f.box(0, 0.24, 0.62, 0.46), text="$24.95", font="bold"),
            BarcodeElement(
                **f.box(0.64, 0.24, 0.36, 0.46),
                symbology="ean13",
                data="9310000000007",
                quiet_zone=False,
            ),
            TextElement(
                **f.box(0, 0.74, 1, 0.26), text="$2.50 per 100 g", align=HAlign.LEFT
            ),
        ],
    )


def ribbon_banner(width: float, height: float, roll: bool) -> LabelDocument:
    stroke = max(0.3, height * 0.02)
    margin = height * 0.12
    text_len = max(height * 6, 120.0)
    return _document(
        width,
        height,
        True,
        [
            ShapeElement(
                x_mm=4,
                y_mm=margin * 0.5,
                w_mm=text_len,
                h_mm=stroke,
                kind=ShapeKind.LINE,
                stroke_mm=stroke,
            ),
            TextElement(
                x_mm=4,
                y_mm=margin,
                w_mm=text_len,
                h_mm=height - 2 * margin,
                text="Happy Birthday!",
                font="bold",
                align=HAlign.CENTER,
            ),
            ShapeElement(
                x_mm=4,
                y_mm=height - margin * 0.5 - stroke,
                w_mm=text_len,
                h_mm=stroke,
                kind=ShapeKind.LINE,
                stroke_mm=stroke,
            ),
        ],
    )


def tape_label(width: float, height: float, roll: bool) -> LabelDocument:
    return _document(
        width,
        height,
        True,
        [
            TextElement(
                x_mm=3,
                y_mm=0,
                w_mm=max(30, height * 4),
                h_mm=height,
                text="Cables & chargers",
                font="bold",
            ),
        ],
    )


TEMPLATES: list[Template] = [
    Template("blank", "Blank", "An empty label", blank),
    Template(
        "shipping", "Shipping label", "Sender, recipient, QR and barcode", shipping
    ),
    Template("address", "Address", "Name and address", address),
    Template("asset", "Asset tag", "QR code with owner and ID", asset_tag),
    Template("price", "Price tag", "Product, price and EAN barcode", price_tag),
    Template(
        "ribbon",
        "Ribbon banner",
        "Big text along a ribbon or roll",
        ribbon_banner,
        for_roll=True,
    ),
    Template("tape", "Tape label", "One line of bold text", tape_label, for_roll=True),
]


def template(key: str) -> Template:
    return next(t for t in TEMPLATES if t.key == key)
