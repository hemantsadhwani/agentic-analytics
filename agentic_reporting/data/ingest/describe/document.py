"""The layer itself: caption every picture, read every scan twice, confirm every number."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any

from agentic_reporting.data.ingest.describe.cache import Cache, cached_caption, cached_read
from agentic_reporting.data.ingest.describe.readers import (
    caption_claim,
    check_second_reader,
    reads_needed,
    second_look_setup,
    second_read_setup,
)
from agentic_reporting.data.ingest.describe.same_numbers import has_numbers, numbers_seen
from agentic_reporting.data.ingest.describe.second_source import confirm
from agentic_reporting.data.ingest.describe.vision import Vision
from agentic_reporting.data.ingest.model import Caption, Element, PageRead, ParsedDoc, ParseResult, Usage
from agentic_reporting.data.ingest.pdfpages import page_text, render_page


@dataclass
class Described:
    """The described document: its captions, the confirmed parts, and what the calls cost."""
    doc: ParsedDoc                                    # scanned pages now hold what was read
    captions: dict[str, Caption] = field(default_factory=dict)       # picture hash -> caption
    confirmed: set[tuple[int, int]] = field(default_factory=set)     # (page, element index)
    calls: int = 0                                    # model calls made now (cache hits are 0)
    cached: int = 0
    cost_usd: float = 0.0
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class DescribeOptions:
    """``second``: the vision set-up for the second read of a scan. None: the same model on a
    larger rendering of the page (a different input, so not the same read twice).
    ``skip``: cache keys of calls that already failed in this run (``warm`` results): not
    asked again, so an unusable reply is paid for once."""
    second: Vision | None = None
    skip: Collection[str] = frozenset()


@dataclass
class _Describing:
    """One describe run: its inputs, what it found so far, and what it will not ask again."""
    parsed: ParseResult
    pdf: bytes
    vision: Vision
    cache: Cache
    options: DescribeOptions
    out: Described
    failed: set[str] = field(default_factory=set)      # pictures that got no caption: not asked again
    # (picture, claim) -> a second look agreed
    seen_twice: dict[tuple[str, str], bool] = field(default_factory=dict)

    def count(self, usage: Usage, was_cached: bool) -> None:
        """Count a cache hit, or a call made now and its cost."""
        if was_cached:
            self.out.cached += 1
        else:
            self.out.calls += max(usage.calls, 1)
            self.out.cost_usd += usage.cost_usd

    def second_read(self, number: int) -> PageRead:
        """The second set-up's read of page ``number``."""
        reader, png = second_read_setup(self.vision, self.options.second, self.pdf, number)
        read, was_cached = cached_read(reader, png, number, self.cache, self.options.skip)
        self.count(read.usage, was_cached)
        return read


def _confirm_page(run: _Describing, page: Any) -> None:
    """Read a picture-only page twice, or confirm what a service read from pixels; code's own
    reads need nothing."""
    needs = reads_needed(page)
    if needs == "read twice":
        # Our own parser found no letters: the page is a picture. Read it, twice.
        first, was_cached = cached_read(run.vision, render_page(run.pdf, page.number), page.number,
                                        run.cache, run.options.skip)
        run.count(first.usage, was_cached)
        elements, ok = confirm(first.elements, run.second_read(page.number).elements)
        if not elements:
            run.out.notes.append(f"page {page.number}: the scan could not be read")
    elif needs == "text layer":
        # A service read this born-digital page from pixels: its own letters confirm it, free.
        elements, ok = confirm(page.elements, text=page_text(run.pdf, page.number))
    elif needs:
        # A service read a scan: one vision read confirms it.
        elements, ok = confirm(page.elements, run.second_read(page.number).elements)
    else:
        return
    page.elements = elements          # the page picture itself is not kept as a figure
    run.out.confirmed |= {(page.number, i) for i in ok}


def _caption_ready(run: _Describing, page_number: int, image: str, png: bytes | None) -> bool:
    """Caption the picture once per document; False when it has no caption."""
    if image not in run.out.captions and image not in run.failed:
        if png is None:
            run.out.notes.append(f"page {page_number}: picture {image[:12]} has no bytes")
            run.failed.add(image)
            return False
        cap, usage, was_cached = cached_caption(run.vision, png, run.cache, run.options.skip)
        run.count(usage, was_cached)
        if cap is None:
            run.out.notes.append(f"page {page_number}: no caption for picture {image[:12]}")
            run.failed.add(image)
            return False
        run.out.captions[image] = cap
    return image in run.out.captions


def _second_look_agrees(run: _Describing, image: str, claim: str, by_parser: bool) -> bool:
    """Did a second look at the picture see every number the claim states? Asked once per
    picture and claim."""
    key = (image, claim)
    if key not in run.seen_twice:
        run.seen_twice[key] = False
        png = run.parsed.images.get(image)
        if png is not None:
            looker, look_at = second_look_setup(run.vision, run.options.second, png, by_parser)
            other, usage, was_cached = cached_caption(looker, look_at, run.cache, run.options.skip)
            run.count(usage, was_cached)
            run.seen_twice[key] = other is not None and numbers_seen(
                claim, f"{other.caption} {other.visible_text}")
    return run.seen_twice[key]


def _picture_confirmed(run: _Describing, page_number: int, e: Element) -> bool:
    """Caption a picture if it needs one; True when its caption states a number that a second
    look confirmed."""
    assert e.image is not None
    if e.text:
        # The parser captioned the picture itself: kept, and if it states a number, our own
        # model looks at the pixels once to see whether the number is there.
        claim, by_parser = e.text, True
    else:
        if not _caption_ready(run, page_number, e.image, run.parsed.images.get(e.image)):
            return False
        claim, by_parser = caption_claim(run.out.captions[e.image]), False
    if not has_numbers(claim):
        return False                      # no number claimed: nothing to confirm
    return _second_look_agrees(run, e.image, claim, by_parser)


def describe(parsed: ParseResult, pdf: bytes, vision: Vision, cache: Cache,
             options: DescribeOptions | None = None) -> Described:
    """Caption every picture; read every scanned page twice; confirm every number not read by
    code. ``options``: the second reader and the calls not to ask again (``DescribeOptions``)."""
    options = options or DescribeOptions()
    check_second_reader(vision, options.second)
    run = _Describing(parsed, pdf, vision, cache, options,
                      Described(doc=parsed.doc.model_copy(deep=True)))
    for page in run.out.doc.pages:
        _confirm_page(run, page)
        for i, e in enumerate(page.elements):
            if e.kind == "figure" and e.image and _picture_confirmed(run, page.number, e):
                run.out.confirmed.add((page.number, i))
    run.out.cost_usd = round(run.out.cost_usd, 8)
    return run.out
