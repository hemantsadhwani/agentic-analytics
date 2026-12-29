"""Captions and page reads are kept, so nothing is paid for twice."""

from __future__ import annotations

import re
from collections.abc import Collection
from typing import Protocol

from agentic_reporting.data.ingest.describe.ask import caption_image, read_page
from agentic_reporting.data.ingest.describe.prompt_texts import CAPTION_PROMPT_VERSION, READ_PROMPT_VERSION
from agentic_reporting.data.ingest.describe.vision import Vision
from agentic_reporting.data.ingest.model import Caption, PageRead, Usage, sha256


class Cache(Protocol):
    """Where captions and page reads are kept (``agentic_reporting.core.blobs``: a folder or S3)."""

    def put(self, key: str, data: bytes, content_type: str) -> str: ...
    def get(self, key: str) -> bytes | None: ...


def slug(text: str) -> str:
    """A model's name as part of a file name."""
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-")


def caption_key(image: str, model: str) -> str:
    """Where a picture's caption is kept: the picture, the model and the prompt version."""
    return f"captions/{image}.{slug(model)}.{CAPTION_PROMPT_VERSION}.json"


def read_key(image: str, model: str) -> str:
    """Where a page's read is kept: the page picture, the model and the prompt version."""
    return f"reads/{image}.{slug(model)}.{READ_PROMPT_VERSION}.json"


def cached_caption(vision: Vision, image_png: bytes, cache: Cache,
                   skip: Collection[str] | None = None) -> tuple[Caption | None, Usage, bool]:
    """The caption of one picture, what it cost now, and whether it came from the cache.
    ``skip``: cache keys whose call already failed in this run (``warm``): not asked again."""
    key = caption_key(sha256(image_png), vision.model)
    if skip and key in skip:
        return None, Usage(model=vision.model, calls=0), True
    hit = cache.get(key)
    if hit is not None:
        cap = Caption.model_validate_json(hit)
        return cap, cap.usage, True
    cap, usage = caption_image(vision, image_png)
    if cap is not None:
        cache.put(key, cap.model_dump_json().encode("utf-8"), "application/json")
    return cap, usage, False


def cached_read(vision: Vision, page_png: bytes, page: int, cache: Cache,
                skip: Collection[str] | None = None) -> tuple[PageRead, bool]:
    """One read of one page, and whether it came from the cache. ``skip``: as in ``cached_caption``."""
    key = read_key(sha256(page_png), vision.model)
    if skip and key in skip:
        return PageRead(page=page, image=sha256(page_png), usage=Usage(model=vision.model, calls=0)), True
    hit = cache.get(key)
    if hit is not None:
        read = PageRead.model_validate_json(hit)
        return read.model_copy(update={"page": page, "elements": [
            e.model_copy(update={"page": page}) for e in read.elements]}), True
    read = read_page(vision, page_png, page)
    if read.elements:                                 # an empty read is not worth remembering
        cache.put(key, read.model_dump_json().encode("utf-8"), "application/json")
    return read, False
