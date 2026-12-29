"""One caption of one picture, one read of one page: the model's JSON, checked for its shape."""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, field_validator

from agentic_reporting.core.providers.base import extract_json
from agentic_reporting.data.ingest.describe.prompt_texts import (
    CAPTION_MAX_TOKENS,
    CAPTION_PROMPT,
    CAPTION_PROMPT_VERSION,
    READ_MAX_TOKENS,
    READ_PROMPT,
    READ_PROMPT_VERSION,
    SYSTEM,
)
from agentic_reporting.data.ingest.describe.vision import Vision, VisionReply
from agentic_reporting.data.ingest.model import Caption, Element, PageRead, Usage, sha256

_CAPTION_KINDS = ("photo", "chart", "diagram", "logo", "placeholder", "text", "other")


class _CaptionReply(BaseModel):
    kind: Literal["photo", "chart", "diagram", "logo", "placeholder", "text", "other"] = "other"
    caption: str = ""
    visible_text: str = ""

    @field_validator("kind", mode="before")
    @classmethod
    def _known_kind(cls, v: Any) -> Any:
        """A kind we did not list ("table", "illustration") is "other", not a lost caption."""
        return v if v in _CAPTION_KINDS else "other"


class _ReadElement(BaseModel):
    kind: Literal["heading", "text", "table"]

    @field_validator("kind", mode="before")
    @classmethod
    def _known_kind(cls, v: Any) -> Any:
        """A kind we did not list ("list", "footer") is text: one odd label must not lose a read."""
        return v if v in ("heading", "text", "table") else "text"
    text: str = ""
    level: int | None = None
    header: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)


class _ReadReply(BaseModel):
    elements: list[_ReadElement] = Field(default_factory=list)


def _usage(vision: Vision, version: str, replies: list[VisionReply]) -> Usage:
    """What these replies cost together, under the model and the prompt version."""
    return Usage(model=vision.model, prompt_version=version, calls=len(replies),
                 input_tokens=sum(r.input_tokens for r in replies),
                 output_tokens=sum(r.output_tokens for r in replies),
                 cost_usd=round(sum(r.cost_usd for r in replies), 8),
                 latency_ms=sum(r.latency_ms for r in replies))


def _ask_json(vision: Vision, image_png: bytes, prompt: str, schema: type[BaseModel],
              max_tokens: int) -> tuple[BaseModel | None, list[VisionReply]]:
    """Ask, and ask once more if the reply is not the JSON we asked for. None after two tries:
    the caller then has no caption (the picture is skipped) or an empty read (not confirmed)."""
    replies: list[VisionReply] = []
    ask = prompt
    for _ in range(2):
        reply = vision.ask(image_png, ask, system=SYSTEM, max_tokens=max_tokens)
        replies.append(reply)
        try:
            return schema.model_validate(json.loads(extract_json(reply.text))), replies
        except (ValueError, ValidationError):
            ask = (prompt + "\n\nYour last reply was not valid JSON in that shape. "
                   "Reply with the JSON object only.")
    return None, replies


def caption_image(vision: Vision, image_png: bytes) -> tuple[Caption | None, Usage]:
    """The caption, or None when two replies were not the JSON asked for; and what the calls
    cost either way (a failed caption was still paid for)."""
    parsed, replies = _ask_json(vision, image_png, CAPTION_PROMPT, _CaptionReply, CAPTION_MAX_TOKENS)
    usage = _usage(vision, CAPTION_PROMPT_VERSION, replies)
    if parsed is None or not isinstance(parsed, _CaptionReply):
        return None, usage
    return Caption(image=sha256(image_png), kind=parsed.kind,
                   caption=" ".join(parsed.caption.split()),
                   visible_text=" ".join(parsed.visible_text.split()), usage=usage), usage


def read_page(vision: Vision, page_png: bytes, page: int) -> PageRead:
    """One read of one scanned page. A reply that never parses is an EMPTY read, which confirms
    nothing: the failure is safe."""
    parsed, replies = _ask_json(vision, page_png, READ_PROMPT, _ReadReply, READ_MAX_TOKENS)
    elements: list[Element] = []
    if isinstance(parsed, _ReadReply):
        for e in parsed.elements:
            width = max([len(e.header)] + [len(r) for r in e.rows]) if e.kind == "table" else 0
            elements.append(Element(
                kind=e.kind, page=page, text=" ".join(e.text.split()),
                level=min(max(e.level or 1, 1), 3) if e.kind == "heading" else None,
                header=[" ".join(c.split()) for c in e.header],
                rows=[[" ".join(c.split()) for c in r] + [""] * (width - len(r)) for r in e.rows],
                read_by="model"))
    return PageRead(page=page, image=sha256(page_png), elements=elements,
                    usage=_usage(vision, READ_PROMPT_VERSION, replies))
