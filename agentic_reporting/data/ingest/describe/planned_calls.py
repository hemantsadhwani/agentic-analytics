"""The model calls a document needs, listed first and then made side by side.

``plan`` lists them, ``warm`` makes one and leaves the reply in the cache, and ``describe`` finds it there.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agentic_reporting.data.ingest.describe.cache import (
    Cache,
    cached_caption,
    cached_read,
    caption_key,
    read_key,
)
from agentic_reporting.data.ingest.describe.readers import (
    Readers,
    caption_claim,
    check_second_reader,
    reads_needed,
    second_look_setup,
    second_read_setup,
)
from agentic_reporting.data.ingest.describe.same_numbers import has_numbers
from agentic_reporting.data.ingest.describe.vision import Vision
from agentic_reporting.data.ingest.model import Caption, Element, ParseResult, Usage, sha256
from agentic_reporting.data.ingest.pdfpages import render_page


def plan(parsed: ParseResult, vision: Vision, cache: Cache,
         second: Vision | None = None) -> list[dict[str, Any]]:
    """Every model call ``describe`` would make for this document and the cache does not hold,
    so a state machine can run them side by side (``warm``) and ``describe`` then finds them
    cached. Items: ``read`` (a scanned page), ``caption`` (a picture; its warm also takes the
    second look when the caption states a number) and ``look`` (only the second look: a
    parser's caption with a number, or our cached caption with a number and no look yet)."""
    check_second_reader(vision, second)
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for page in parsed.doc.pages:
        needs = reads_needed(page)
        if needs == "read twice":
            items += [{"what": "read", "page": page.number, "second": False},
                      {"what": "read", "page": page.number, "second": True}]
            continue                          # the page's own picture is not captioned
        if needs == "second read":
            items.append({"what": "read", "page": page.number, "second": True})
        for e in page.elements:
            if e.kind != "figure" or not e.image or e.image in seen:
                continue
            seen.add(e.image)
            items += _picture_items(e, parsed.images.get(e.image), Readers(vision, second), cache)
    return items


def _picture_items(e: Element, png: bytes | None, readers: Readers,
                   cache: Cache) -> list[dict[str, Any]]:
    """The calls one picture still needs: a caption, a second look, or nothing."""
    if e.text:
        if has_numbers(e.text) and png is not None:
            looker, look_at = second_look_setup(readers.vision, readers.second, png, True)
            if cache.get(caption_key(sha256(look_at), looker.model)) is None:
                return [{"what": "look", "image": e.image, "by_parser": True}]
        return []
    hit = cache.get(caption_key(e.image or "", readers.vision.model))
    if hit is None:
        return [{"what": "caption", "image": e.image}]
    cap = Caption.model_validate_json(hit)
    if has_numbers(caption_claim(cap)) and png is not None:
        looker, look_at = second_look_setup(readers.vision, readers.second, png, False)
        if cache.get(caption_key(sha256(look_at), looker.model)) is None:
            return [{"what": "look", "image": e.image, "by_parser": False}]
    return []


@dataclass
class _Warming:
    """One planned item's calls: who makes them, and what they cost and which failed so far."""
    readers: Readers
    cache: Cache
    calls: int = 0
    cost: float = 0.0
    failed: list[str] = field(default_factory=list)

    def paid(self, usage: Usage, was_cached: bool) -> None:
        """Count a call that was made now; a cache hit costs nothing."""
        if not was_cached:
            self.calls += max(usage.calls, 1)
            self.cost += usage.cost_usd

    def look(self, png: bytes, by_parser: bool) -> None:
        """The second look at a picture whose caption states a number."""
        looker, look_at = second_look_setup(self.readers.vision, self.readers.second, png, by_parser)
        other, usage, was_cached = cached_caption(looker, look_at, self.cache)
        self.paid(usage, was_cached)
        if other is None:
            self.failed.append(caption_key(sha256(look_at), looker.model))

    def caption(self, png: bytes) -> None:
        """A picture's caption, and the second look when the caption states a number."""
        vision = self.readers.vision
        cap, usage, was_cached = cached_caption(vision, png, self.cache)
        self.paid(usage, was_cached)
        if cap is None:
            self.failed.append(caption_key(sha256(png), vision.model))
        elif has_numbers(caption_claim(cap)):
            self.look(png, False)

    def read(self, pdf: bytes, number: int, second_read: bool) -> None:
        """One read of a scanned page: the first, or the second set-up's."""
        vision, second = self.readers.vision, self.readers.second
        reader, page_png = (second_read_setup(vision, second, pdf, number) if second_read
                            else (vision, render_page(pdf, number)))
        read, was_cached = cached_read(reader, page_png, number, self.cache)
        self.paid(read.usage, was_cached)
        if not read.elements:
            self.failed.append(read_key(sha256(page_png), reader.model))


def warm(item: dict[str, Any], pdf: bytes, png: bytes | None, readers: Readers,
         cache: Cache) -> dict[str, Any]:
    """Make one planned item's calls and leave the results in the cache. Returns what they cost
    now and the cache keys of calls that failed (``describe`` is then told not to ask again)."""
    check_second_reader(readers.vision, readers.second)
    warming = _Warming(readers, cache)
    if item["what"] in ("caption", "look"):
        if png is None:
            return {**item, "ok": False, "calls": 0, "cost_usd": 0.0, "failed": []}
        if item["what"] == "look":
            warming.look(png, bool(item.get("by_parser")))
        else:
            warming.caption(png)
    else:
        warming.read(pdf, int(item["page"]), bool(item.get("second")))
    return {**item, "ok": not warming.failed, "calls": warming.calls,
            "cost_usd": round(warming.cost, 8), "failed": warming.failed}
