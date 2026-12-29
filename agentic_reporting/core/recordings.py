"""What ``recorded_replies.py`` keeps of one model call, and where.

Three things can come out of a call: a reply, a picked tool, or a reply that did not fit the wanted type
(``ValidationError``; it was paid too, and callers act on its text). ``pack`` turns one into JSON
and ``unpack`` turns it back. ``pack`` tries the way back first: what would come back different is not kept.

The recordings lie in a ``blobs`` store: a local folder, or S3 under a prefix.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ValidationError

from agentic_reporting.core.blobs import LocalBlobs, open_blobs
from agentic_reporting.core.providers.base import LLMResponse, ToolChoice

Outcome = LLMResponse | ToolChoice | ValidationError
DEFAULT_FOLDER = Path(".agentic_reporting") / "recorded_replies"      # git ignores it
STORE_VARIABLE = "REPLY_STORE"


class Recordings(Protocol):
    """The two calls recorded replies need. Every ``blobs.BlobStore`` has them."""

    def get(self, key: str) -> bytes | None: ...
    def put(self, key: str, data: bytes, content_type: str) -> str: ...


def open_recordings(url: str | None = None) -> Recordings:
    """The store at ``url`` or ``$REPLY_STORE``, else a local folder.

    Forms: ``file:///folder`` and ``s3://bucket/prefix``. Never the product's own ``$BLOB_STORE``:
    test recordings do not belong next to reports."""
    url = url or os.environ.get(STORE_VARIABLE)
    if not url:
        return LocalBlobs(DEFAULT_FOLDER)
    if url.startswith("s3://") and not url.removeprefix("s3://").partition("/")[2].strip("/"):
        raise ValueError(f"{url!r} has no prefix: recordings never lie at the top of a bucket")
    return open_blobs(url)


def pack(outcome: Outcome, schema: type[BaseModel] | None) -> bytes | None:
    """``outcome`` as JSON, or None when it would not come back the same."""
    try:
        data = json.dumps(_note(outcome)).encode("utf-8")
        came_back = unpack(data, schema)
    except (TypeError, ValueError, KeyError):
        return None
    return data if _same(came_back, outcome) else None


def unpack(data: bytes, schema: type[BaseModel] | None) -> Outcome:
    """The outcome in ``data``. Raises ``ValueError`` when it does not fit today's ``schema``."""
    note = json.loads(data)
    kind, body = note["kind"], note["body"]
    if kind == "tool":
        return ToolChoice.model_validate(body)
    if kind == "unusable":
        return _error_from(body)
    reply = LLMResponse.model_validate(body)
    if schema is None or reply.parsed is None:
        return reply
    return reply.model_copy(update={"parsed": schema.model_validate(reply.parsed)})


def _note(outcome: Outcome) -> dict[str, Any]:
    if isinstance(outcome, ValidationError):
        return {"kind": "unusable", "body": _error_note(outcome)}
    kind = "tool" if isinstance(outcome, ToolChoice) else "reply"
    return {"kind": kind, "body": outcome.model_dump(mode="json")}


def _same(one: Outcome, other: Outcome) -> bool:
    if isinstance(one, ValidationError) or isinstance(other, ValidationError):
        return str(one) == str(other)
    return one == other


# --- a reply that did not fit its type -------------------------------------------------------------

def _error_note(error: ValidationError) -> dict[str, Any]:
    """The parts pydantic builds the same error from. Its wording depends on how the input arrived."""
    lines = [_line_note(found) for found in error.errors(include_url=False)]
    for arrived_as in ("json", "python"):
        note = {"title": error.title, "arrived_as": arrived_as, "lines": lines}
        if str(_error_from(note)) == str(error):
            return note
    raise ValueError("this error cannot be built again")


def _line_note(found: Any) -> dict[str, Any]:
    line = {"type": found["type"], "loc": list(found["loc"]), "input": found["input"]}
    if "ctx" in found:
        line["ctx"] = {name: str(value) if isinstance(value, Exception) else value
                       for name, value in found["ctx"].items()}
    return line


def _error_from(note: dict[str, Any]) -> ValidationError:
    arrived_as: Literal["json", "python"] = note["arrived_as"]
    lines = [{**line, "loc": tuple(line["loc"])} for line in note["lines"]]
    for line in lines:
        if line["type"] in _OWN_RULES:                 # our own validator: pydantic wants its exception
            line["ctx"] = {"error": _OWN_RULES[line["type"]](line["ctx"]["error"])}
    return ValidationError.from_exception_data(note["title"], lines, input_type=arrived_as)


_OWN_RULES = {"value_error": ValueError, "assertion_error": AssertionError}
