from __future__ import annotations

import base64
import io

import pytest
from PIL import Image

from labelle.lib.document import (
    BarcodeElement,
    DocumentError,
    ImageElement,
    LabelDocument,
    QrElement,
    ShapeElement,
    ShapeKind,
    TextElement,
)
from labelle.lib.document_render import (
    element_box,
    qr_matrix,
    render_document,
    render_element,
)

DPI = 203


def _all_elements() -> list:
    png = io.BytesIO()
    Image.linear_gradient("L").save(png, "PNG")
    image = ImageElement(x_mm=60, y_mm=40, w_mm=30, h_mm=30, filename="g.png")
    image.data_b64 = base64.b64encode(png.getvalue()).decode()
    return [
        TextElement(x_mm=5, y_mm=5, w_mm=90, h_mm=20, text="Hello\nWorld"),
        QrElement(x_mm=5, y_mm=30, w_mm=30, h_mm=30, data="hello"),
        BarcodeElement(x_mm=5, y_mm=70, w_mm=90, h_mm=20, data="ABC-123"),
        ShapeElement(kind=ShapeKind.ELLIPSE, x_mm=40, y_mm=30, w_mm=15, h_mm=15),
        image,
    ]


def test_json_round_trip():
    document = LabelDocument(width_mm=101.6, height_mm=152.4, elements=_all_elements())
    document.meta["media"] = "4x6in"
    restored = LabelDocument.from_json(document.to_json())
    assert restored.to_dict() == document.to_dict()
    assert isinstance(restored.elements[0], TextElement)


def test_rejects_foreign_json():
    with pytest.raises(DocumentError):
        LabelDocument.from_json('{"hello": 1}')
    with pytest.raises(DocumentError):
        LabelDocument.from_json("not json")


def test_auto_length_follows_content():
    document = LabelDocument(height_mm=25, auto_length=True, end_margin_mm=4)
    assert document.effective_width_mm() == LabelDocument.MIN_LENGTH_MM
    document.elements.append(TextElement(x_mm=10, w_mm=50))
    assert document.effective_width_mm() == 64


def test_render_document_size_and_no_errors():
    document = LabelDocument(width_mm=101.6, height_mm=152.4, elements=_all_elements())
    result = render_document(document, DPI)
    assert result.image.size == (812, 1218)
    assert result.errors == {}
    assert result.image.getbbox() is not None


def test_render_document_size_override():
    document = LabelDocument(width_mm=100, height_mm=50)
    assert render_document(document, DPI, size_px=(10, 20)).image.size == (10, 20)


def test_text_stays_in_its_box():
    element = TextElement(x_mm=0, y_mm=0, w_mm=40, h_mm=10, text="A long line of text")
    image = render_element(element, DPI)
    box = element_box(element, DPI)
    assert image.size == (box.w, box.h)
    bbox = image.getbbox()
    assert bbox is not None
    # Auto-fit fills the box along at least one axis
    assert bbox[2] - bbox[0] > box.w * 0.8 or bbox[3] - bbox[1] > box.h * 0.6


def test_rotation_keeps_the_box():
    element = TextElement(w_mm=40, h_mm=10, text="Rotated", rotation=90)
    image = render_element(element, DPI)
    box = element_box(element, DPI)
    assert image.size == (box.w, box.h)


def test_qr_modules_are_whole_dots():
    element = QrElement(w_mm=20, h_mm=20, data="hello", quiet_zone=0)
    image = render_element(element, DPI)
    n = len(qr_matrix(element))
    bbox = image.getbbox()
    assert bbox is not None
    assert (bbox[2] - bbox[0]) % n == 0


def test_errors_are_reported_per_element():
    too_small = QrElement(w_mm=1, h_mm=1, data="x" * 200)
    bad_barcode = BarcodeElement(symbology="ean13", data="not a number")
    document = LabelDocument(elements=[too_small, bad_barcode])
    result = render_document(document, DPI)
    assert set(result.errors) == {too_small.id, bad_barcode.id}


def test_inverted_element_is_opaque():
    background = ShapeElement(x_mm=0, y_mm=0, w_mm=20, h_mm=20, fill=True)
    inverted = TextElement(x_mm=5, y_mm=5, w_mm=10, h_mm=10, text="", invert=True)
    result = render_document(
        LabelDocument(width_mm=20, height_mm=20, elements=[background, inverted]), DPI
    )
    box = element_box(inverted, DPI)
    # An empty inverted text box is solid black, covering what's below
    assert result.image.getpixel((box.x + 2, box.y + 2))
    plain = TextElement(x_mm=5, y_mm=5, w_mm=10, h_mm=10, text="")
    result = render_document(
        LabelDocument(width_mm=20, height_mm=20, elements=[background, plain]), DPI
    )
    # A plain element doesn't erase what's below it
    assert result.image.getpixel((box.x + 2, box.y + 2))


def test_clone_gets_new_id():
    element = TextElement()
    assert element.clone().id != element.id
    assert element.clone(new_id=False).id == element.id
