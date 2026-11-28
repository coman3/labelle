"""Render label documents into 1-bit bitmaps at a printer's native resolution.

Pixels equal to 1 are burned (labelle's convention). Elements are rendered
directly at the target dpi, never scaled afterwards, so text, barcodes and QR
codes stay crisp, and barcode/QR modules are a whole number of printer dots.
"""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass, field
from functools import lru_cache

import barcode as barcode_module
from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps

from labelle.lib.constants import MM_PER_INCH, QRCode
from labelle.lib.document import (
    BarcodeElement,
    Element,
    HAlign,
    ImageElement,
    LabelDocument,
    QrElement,
    ShapeElement,
    ShapeKind,
    TextElement,
    VAlign,
)
from labelle.lib.font_config import FontStyle, get_font_path

LOG = logging.getLogger(__name__)

BARCODE_QUIET_ZONE_MODULES = 10
MIN_FONT_PX = 4


class ElementRenderError(Exception):
    pass


@dataclass
class RenderResult:
    image: Image.Image
    #: Errors by element id; such elements are left blank
    errors: dict[str, str] = field(default_factory=dict)


def mm_to_dots(mm: float, dpi: float) -> int:
    return round(mm * dpi / MM_PER_INCH)


@dataclass(frozen=True)
class PixelBox:
    x: int
    y: int
    w: int
    h: int


def element_box(element: Element, dpi: float) -> PixelBox:
    """Snap an element's box to whole dots, so adjacent boxes tile exactly."""
    x0 = mm_to_dots(element.x_mm, dpi)
    y0 = mm_to_dots(element.y_mm, dpi)
    x1 = mm_to_dots(element.x_mm + element.w_mm, dpi)
    y1 = mm_to_dots(element.y_mm + element.h_mm, dpi)
    return PixelBox(x0, y0, max(1, x1 - x0), max(1, y1 - y0))


# --- Fonts ---


@lru_cache(maxsize=32)
def _font_path(font: str) -> str:
    styles = {s.value for s in FontStyle}
    if font in styles:
        return str(get_font_path(style=font))
    return str(get_font_path(font=font))


@lru_cache(maxsize=512)
def _font(font: str, size_px: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(_font_path(font), size_px)


def _text_layout(
    text: str, font: ImageFont.FreeTypeFont, line_spacing: float, align: HAlign
) -> tuple[int, tuple[int, int, int, int]]:
    spacing = round(font.size * (line_spacing - 1.0))
    probe = ImageDraw.Draw(Image.new("1", (1, 1)))
    bbox = probe.multiline_textbbox(
        (0, 0), text, font=font, spacing=spacing, align=align.value
    )
    return spacing, (int(bbox[0]), int(bbox[1]), int(bbox[2]), int(bbox[3]))


def fit_font_px(element: TextElement, w: int, h: int) -> int:
    """Find the largest font size (in px) at which the text fits the box."""
    text = element.text or " "
    lo, hi = MIN_FONT_PX, max(MIN_FONT_PX, h * 2)
    best = MIN_FONT_PX
    while lo <= hi:
        mid = (lo + hi) // 2
        _, bbox = _text_layout(
            text, _font(element.font, mid), element.line_spacing, element.align
        )
        if bbox[2] - bbox[0] <= w and bbox[3] - bbox[1] <= h:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def font_px_for(element: TextElement, w: int, h: int, dpi: float) -> int:
    if element.size_pt is None:
        return fit_font_px(element, w, h)
    return max(MIN_FONT_PX, round(element.size_pt * dpi / 72))


def _render_text(element: TextElement, w: int, h: int, dpi: float) -> Image.Image:
    image = Image.new("1", (w, h), 0)
    if not element.text:
        return image
    font = _font(element.font, font_px_for(element, w, h, dpi))
    spacing, bbox = _text_layout(
        element.text, font, element.line_spacing, element.align
    )
    text_w, text_h = bbox[2] - bbox[0], bbox[3] - bbox[1]
    if element.align == HAlign.LEFT:
        x = 0
    elif element.align == HAlign.CENTER:
        x = (w - text_w) // 2
    else:
        x = w - text_w
    if element.valign == VAlign.TOP:
        y = 0
    elif element.valign == VAlign.MIDDLE:
        y = (h - text_h) // 2
    else:
        y = h - text_h
    draw = ImageDraw.Draw(image)
    draw.multiline_text(
        (x - bbox[0], y - bbox[1]),
        element.text,
        fill=1,
        font=font,
        spacing=spacing,
        align=element.align.value,
    )
    return image


# --- Codes ---


def qr_matrix(element: QrElement) -> list[list[int]]:
    if not element.data:
        raise ElementRenderError("QR code has no data")
    try:
        code = QRCode(element.data, error=element.error_correction)
    except Exception as e:
        raise ElementRenderError(f"QR code: {e}") from e
    return code.code


def _render_qr(element: QrElement, w: int, h: int) -> Image.Image:
    matrix = qr_matrix(element)
    modules = len(matrix) + 2 * element.quiet_zone
    module_px = min(w, h) // modules
    if module_px < 1:
        raise ElementRenderError("QR code is too small for its data")
    image = Image.new("1", (w, h), 0)
    draw = ImageDraw.Draw(image)
    size = modules * module_px
    x0 = (w - size) // 2 + element.quiet_zone * module_px
    y0 = (h - size) // 2 + element.quiet_zone * module_px
    for r, row in enumerate(matrix):
        for c, value in enumerate(row):
            if value:
                draw.rectangle(
                    (
                        x0 + c * module_px,
                        y0 + r * module_px,
                        x0 + (c + 1) * module_px - 1,
                        y0 + (r + 1) * module_px - 1,
                    ),
                    fill=1,
                )
    return image


def barcode_modules(element: BarcodeElement) -> tuple[str, str]:
    """Return the barcode's module string (1 = bar) and its human-readable text."""
    if not element.data:
        raise ElementRenderError("Barcode has no data")
    try:
        code = barcode_module.get(element.symbology, element.data)
        line = code.build()[0]
        human = code.get_fullcode()
    except Exception as e:
        raise ElementRenderError(f"Barcode: {e}") from e
    # Guard bars (G) of EAN/UPC are drawn like ordinary bars
    return line.replace("G", "1"), str(human)


def _render_barcode(element: BarcodeElement, w: int, h: int, dpi: float) -> Image.Image:
    line, human = barcode_modules(element)
    quiet = BARCODE_QUIET_ZONE_MODULES if element.quiet_zone else 0
    module_px = w // (len(line) + 2 * quiet)
    if module_px < 1:
        raise ElementRenderError("Barcode is too long for its box")
    image = Image.new("1", (w, h), 0)
    draw = ImageDraw.Draw(image)
    bars_h = h
    if element.show_text:
        font_px = max(MIN_FONT_PX, min(round(h * 0.22), mm_to_dots(4, dpi)))
        font = _font("regular", font_px)
        text_box = draw.textbbox((0, 0), human, font=font)
        text_h = text_box[3] - text_box[1]
        gap = max(1, font_px // 6)
        bars_h = h - text_h - gap
        if bars_h < 4:
            raise ElementRenderError("Barcode box is too short")
        text_w = text_box[2] - text_box[0]
        draw.text(
            ((w - text_w) // 2 - text_box[0], h - text_h - text_box[1]),
            human,
            fill=1,
            font=font,
        )
    x = (w - len(line) * module_px) // 2
    run_start = None
    for i, bit in enumerate(line + "0"):
        if bit == "1" and run_start is None:
            run_start = i
        elif bit != "1" and run_start is not None:
            draw.rectangle(
                (x + run_start * module_px, 0, x + i * module_px - 1, bars_h - 1),
                fill=1,
            )
            run_start = None
    return image


# --- Images and shapes ---


def _render_image(element: ImageElement, w: int, h: int) -> Image.Image:
    raw = element.image_bytes
    if not raw:
        raise ElementRenderError("No image selected")
    try:
        source = Image.open(io.BytesIO(raw))
        source = ImageOps.exif_transpose(source)
    except Exception as e:
        raise ElementRenderError(f"Cannot read image: {e}") from e
    if source.mode in ("RGBA", "LA", "P"):
        source = source.convert("RGBA")
        background = Image.new("RGBA", source.size, "white")
        source = Image.alpha_composite(background, source)
    gray = source.convert("L")
    if element.keep_aspect:
        fitted = ImageOps.contain(gray, (w, h), Image.Resampling.LANCZOS)
    else:
        fitted = gray.resize((w, h), Image.Resampling.LANCZOS)
    ink = ImageOps.invert(fitted)  # bright = dark in the source = burned
    if element.dither:
        bitmap = ink.convert("1", dither=Image.Dither.FLOYDSTEINBERG)
    else:
        threshold = 255 - element.threshold
        bitmap = ink.point(lambda v: 255 if v > threshold else 0).convert("1")
    image = Image.new("1", (w, h), 0)
    image.paste(bitmap, ((w - bitmap.width) // 2, (h - bitmap.height) // 2))
    return image


def _render_shape(element: ShapeElement, w: int, h: int, dpi: float) -> Image.Image:
    image = Image.new("1", (w, h), 0)
    draw = ImageDraw.Draw(image)
    stroke = max(1, mm_to_dots(element.stroke_mm, dpi))
    box = (0, 0, w - 1, h - 1)
    fill = 1 if element.fill else None
    if element.kind == ShapeKind.RECTANGLE:
        radius = mm_to_dots(element.corner_radius_mm, dpi)
        if radius > 0:
            draw.rounded_rectangle(
                box, radius=radius, outline=1, width=stroke, fill=fill
            )
        else:
            draw.rectangle(box, outline=1, width=stroke, fill=fill)
    elif element.kind == ShapeKind.ELLIPSE:
        draw.ellipse(box, outline=1, width=stroke, fill=fill)
    elif element.kind == ShapeKind.LINE:
        if w >= h:
            y0 = (h - stroke) // 2
            draw.rectangle((0, y0, w - 1, y0 + stroke - 1), fill=1)
        else:
            x0 = (w - stroke) // 2
            draw.rectangle((x0, 0, x0 + stroke - 1, h - 1), fill=1)
    return image


# --- Elements and documents ---

_ROTATIONS = {
    90: Image.Transpose.ROTATE_270,  # PIL rotates counter-clockwise
    180: Image.Transpose.ROTATE_180,
    270: Image.Transpose.ROTATE_90,
}


def render_element(element: Element, dpi: float) -> Image.Image:
    """Render an element into a bitmap the size of its (dot-snapped) box."""
    box = element_box(element, dpi)
    w, h = box.w, box.h
    if element.rotation in (90, 270):
        w, h = h, w
    if isinstance(element, TextElement):
        image = _render_text(element, w, h, dpi)
    elif isinstance(element, QrElement):
        image = _render_qr(element, w, h)
    elif isinstance(element, BarcodeElement):
        image = _render_barcode(element, w, h, dpi)
    elif isinstance(element, ImageElement):
        image = _render_image(element, w, h)
    elif isinstance(element, ShapeElement):
        image = _render_shape(element, w, h, dpi)
    else:
        raise ElementRenderError(f"Unsupported element {type(element).__name__}")
    if element.rotation in _ROTATIONS:
        image = image.transpose(_ROTATIONS[element.rotation])
    if element.invert:
        image = ImageOps.invert(image.convert("L")).convert("1")
    return image


def page_size_px(document: LabelDocument, dpi: float) -> tuple[int, int]:
    return (
        max(1, mm_to_dots(document.effective_width_mm(), dpi)),
        max(1, mm_to_dots(document.height_mm, dpi)),
    )


def render_document(
    document: LabelDocument,
    dpi: float,
    size_px: tuple[int, int] | None = None,
) -> RenderResult:
    """Render the whole page.

    size_px overrides the page size, e.g. to match a printer's exact dot count.
    Elements are composited in order; inverted elements are opaque, others are
    combined so that overlapping ink adds up.
    """
    width, height = size_px or page_size_px(document, dpi)
    page = Image.new("1", (width, height), 0)
    errors: dict[str, str] = {}
    for element in document.elements:
        try:
            image = render_element(element, dpi)
        except ElementRenderError as e:
            errors[element.id] = str(e)
            LOG.debug(f"Element {element.id}: {e}")
            continue
        box = element_box(element, dpi)
        if element.invert:
            page.paste(image, (box.x, box.y))
        else:
            layer = Image.new("1", (width, height), 0)
            layer.paste(image, (box.x, box.y))
            page = ImageChops.logical_or(page, layer)
    return RenderResult(page, errors)


def bitmap_to_preview(
    bitmap: Image.Image,
    ink: str | tuple[int, int, int] = "black",
    paper: str | tuple[int, int, int] = "white",
) -> Image.Image:
    """Colorize a 1-bit bitmap (1 = ink) for display."""
    mask = bitmap.convert("L")
    out = Image.new("RGB", bitmap.size, paper)
    out.paste(Image.new("RGB", bitmap.size, ink), mask=mask)
    return out


__all__ = [
    "ElementRenderError",
    "RenderResult",
    "bitmap_to_preview",
    "element_box",
    "fit_font_px",
    "mm_to_dots",
    "page_size_px",
    "render_document",
    "render_element",
]
