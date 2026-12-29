"""Small PDF helpers every parser and the describe layer share. Needs pypdfium2 (extra ``ingest``).

    kinds = [page_kind(pdf, n) for n in range(1, page_count(pdf) + 1)]
    png = render_page(pdf, 3)                 # for a vision model
    text = page_text(pdf, 3)                  # the letters stored in the file ("" for a scan)

Why one place: a managed parser (Textract, Data Automation) reads every page from pixels and
does not say whether the page had real letters. We decide that ourselves, the same way for every
parser, so "born-digital or scan" never depends on who parsed the file.

pdfium (BSD / Apache 2) renders and extracts text; nothing here calls a network.
"""

from __future__ import annotations

import io
from typing import Any

from agentic_reporting.data.ingest.model import Box, PageKind, sha256

PAGE_RENDER_SCALE = 2.0        # 144 DPI: enough for 10-point print, small enough to send to a model
SCAN_MAX_CHARS = 16            # fewer letters than this in the text layer: the page is a picture


def _open(pdf: bytes) -> Any:
    import pypdfium2 as pdfium
    return pdfium.PdfDocument(pdf)


def page_count(pdf: bytes) -> int:
    doc = _open(pdf)
    try:
        return len(doc)
    finally:
        doc.close()


def page_size(pdf: bytes, page: int) -> tuple[float, float]:
    """Width and height of page ``page`` (1-based), in points."""
    doc = _open(pdf)
    try:
        w, h = doc[page - 1].get_size()
        return float(w), float(h)
    finally:
        doc.close()


def page_text(pdf: bytes, page: int) -> str:
    """The text layer of page ``page`` (1-based): the letters stored in the file. "" for a scan."""
    doc = _open(pdf)
    try:
        textpage = doc[page - 1].get_textpage()
        try:
            return textpage.get_text_bounded()
        finally:
            textpage.close()
    finally:
        doc.close()


def page_kind(pdf: bytes, page: int) -> PageKind:
    letters = sum(1 for c in page_text(pdf, page) if not c.isspace())
    return "scanned" if letters < SCAN_MAX_CHARS else "digital"


def render_page(pdf: bytes, page: int, scale: float = PAGE_RENDER_SCALE) -> bytes:
    """Page ``page`` (1-based) as PNG bytes."""
    doc = _open(pdf)
    try:
        image = doc[page - 1].render(scale=scale).to_pil()
        buf = io.BytesIO()
        image.save(buf, format="PNG", optimize=True)
        return buf.getvalue()
    finally:
        doc.close()


def crop(png: bytes, box: Box, pad: float = 0.005) -> bytes:
    """The part of a page picture inside ``box`` (page fractions), as PNG bytes."""
    from PIL import Image
    image = Image.open(io.BytesIO(png))
    w, h = image.size
    x0, top, x1, bottom = box
    area = (max(0, int((x0 - pad) * w)), max(0, int((top - pad) * h)),
            min(w, int((x1 + pad) * w) + 1), min(h, int((bottom + pad) * h) + 1))
    buf = io.BytesIO()
    image.crop(area).convert("RGB").save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def enlarge(png: bytes, factor: float) -> bytes:
    """The same picture, ``factor`` times larger: another input for a second look by one model."""
    from PIL import Image
    image = Image.open(io.BytesIO(png)).convert("RGB")
    size = (max(1, round(image.width * factor)), max(1, round(image.height * factor)))
    buf = io.BytesIO()
    image.resize(size, Image.Resampling.LANCZOS).save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def for_model(png: bytes, max_bytes: int = 1_000_000, max_side: int = 2400) -> tuple[bytes, str]:
    """The picture as a model request can carry it: ``(bytes, "png" | "jpeg")``.

    A rendered scan is noise to PNG and can be several megabytes; some models refuse a request
    that large ("Request exceeds the maximum allowed size", found on the first real run). A
    small PNG goes as it is. A large one is sent as JPEG, and shrunk only if it must be."""
    from PIL import Image, UnidentifiedImageError
    try:
        image = Image.open(io.BytesIO(png))
    except UnidentifiedImageError:
        if len(png) <= max_bytes:
            return png, "png"                 # not ours to judge: the model says if it is bad
        raise
    if len(png) <= max_bytes and max(image.size) <= max_side:
        return png, "png"
    image = image.convert("RGB")
    quality = 90
    while True:
        if max(image.size) > max_side:
            ratio = max_side / max(image.size)
            image = image.resize((round(image.width * ratio), round(image.height * ratio)),
                                 Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        image.save(buf, format="JPEG", quality=quality, optimize=True)
        if buf.tell() <= max_bytes or (quality <= 60 and max_side <= 1200):
            return buf.getvalue(), "jpeg"
        if quality > 60:
            quality -= 10
        else:
            max_side = int(max_side * 0.85)


def page_hash(pdf: bytes, page: int) -> str:
    """A fingerprint of what the page holds: its letters and a small rendering of it. A page
    that looks and reads the same has the same hash, whatever file it came in."""
    return sha256(page_text(pdf, page).encode("utf-8") + b"\0" + render_page(pdf, page, 0.5))
