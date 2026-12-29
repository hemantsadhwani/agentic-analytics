"""Who reads: the first vision set-up, the second one, and which page or picture needs both."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agentic_reporting.data.ingest.describe.vision import Vision
from agentic_reporting.data.ingest.model import Caption
from agentic_reporting.data.ingest.pdfpages import PAGE_RENDER_SCALE, enlarge, render_page

SECOND_READ_SCALE = 1.5          # the second read of the same model sees a larger rendering


def vendor(model: str) -> str:
    """``apac.amazon.nova-lite-v1:0`` -> ``amazon``; ``google.gemma-3-12b-it`` -> ``google``."""
    parts = model.split(".")
    return parts[1] if len(parts) > 2 and parts[0] in REGION_PREFIXES else parts[0]


REGION_PREFIXES = {"us", "eu", "apac", "jp", "au", "in", "ca", "global", "us-gov"}


def check_second_reader(vision: Vision, second: Vision | None) -> None:
    """A second reader must be independent of the first. Measured 16 Dec 2026
    (``eval/results/vision_bench.json``, ``addendum_pairs``): two Gemma models confirmed a date
    that both misread the same way; no pair from two vendors confirmed a wrong row. So the
    second reader is another vendor's model, or (offline, and as a last resort) left out."""
    if second is None:
        return
    if second.model == vision.model or vendor(second.model) == vendor(vision.model):
        raise ValueError(f"the second reader ({second.model}) must come from another vendor than "
                         f"the first ({vision.model}): one family repeats its own misreads")


def second_read_setup(vision: Vision, second: Vision | None, pdf: bytes,
                      number: int) -> tuple[Vision, bytes]:
    """Who makes the second read of a scanned page, and of which picture."""
    if second is not None:
        return second, render_page(pdf, number)
    return vision, render_page(pdf, number, PAGE_RENDER_SCALE * SECOND_READ_SCALE)


def reads_needed(page: Any) -> str:
    """What ``describe`` does with a page: "read twice" (our parser found no letters),
    "second read" (a service read a scan), "text layer" (a service read a born-digital page),
    or "" (code read it: nothing to confirm)."""
    words = [e for e in page.elements if e.kind != "figure"]
    if page.kind == "scanned" and not words:
        return "read twice"
    if any(e.read_by != "code" for e in words):
        return "text layer" if page.kind == "digital" else "second read"
    return ""


def second_look_setup(vision: Vision, second: Vision | None, png: bytes,
                      by_parser: bool) -> tuple[Vision, bytes]:
    """Who takes the second look at a picture whose caption states a number, and at what.
    A parser's caption: our own model, on the pixels. Our model's caption: the second model on
    the same picture, or (no second model) the same model on an enlarged copy."""
    if by_parser:
        return vision, png
    if second is not None:
        return second, png
    return vision, enlarge(png, SECOND_READ_SCALE)


def caption_claim(cap: Caption) -> str:
    """Everything a caption states: its sentence and the words it read in the picture."""
    return f"{cap.caption} {cap.visible_text}"


@dataclass(frozen=True)
class Readers:
    """The two vision set-ups of one run: the first reader, and the second (None: the first,
    on a larger picture)."""
    vision: Vision
    second: Vision | None = None
