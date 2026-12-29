"""Layer 2, parse: one interface, three parsers, one output shape (``model.ParsedDoc``).

    parser = get_parser("own")                      # "own" | "textract" | "bda"
    result = parse(parser, pdf_bytes, "price-list")

The parser is a replaceable part on purpose (ADR-0038): our own pipeline, Amazon Textract and
Bedrock Data Automation are measured on the same pages, and the one that wins is deployed.

**Two calls, not one.** A managed parser is a job that takes a while. ``start`` hands the file
over and returns a token at once; ``result`` returns the parsed document, or ``None`` while the
job runs. The state machine waits between the two with a Wait state, so nobody pays a function
to sleep. Our own parser has nothing to wait for: its ``start`` returns ``""`` and its
``result`` parses on the spot. ``parse`` is the blocking form, for a laptop and the eval.

A parser never captions a picture with our model and never reads a scan with it: that is the
describe layer. A managed parser that brings its own caption or OCR text marks it ``read_by``
``model`` or ``ocr``, and the describe layer confirms its numbers like anyone else's.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from agentic_reporting.data.ingest.model import ParseResult

PARSERS = ("own", "textract", "bda")


@dataclass(frozen=True)
class Source:
    """Where the file lies in S3. Managed parsers read it there; our own parser ignores it."""
    bucket: str
    key: str

    @property
    def uri(self) -> str:
        return f"s3://{self.bucket}/{self.key}"


class Parser(Protocol):
    name: str                                    # "own@1", "textract@1", "bda@1"

    def start(self, pdf: bytes, doc_id: str, source: Source | None = None) -> str: ...

    def result(self, token: str, pdf: bytes, doc_id: str) -> ParseResult | None: ...


class ParseFailed(RuntimeError):
    """The parser gave up on this file (a failed job, an unreadable PDF). Not retried."""


@dataclass(frozen=True)
class Polling:
    """How ``parse`` waits for a managed job: the pause between asks, when to give up, and the
    sleep it pauses with (a test passes its own)."""
    poll_seconds: float = 3.0
    timeout_seconds: float = 600.0
    sleep: Callable[[float], Any] = time.sleep


def parse(parser: Parser, pdf: bytes, doc_id: str, source: Source | None = None,
          polling: Polling | None = None) -> ParseResult:
    """Start, then ask until the result is there. For laptops and evals; the cloud waits in
    the state machine instead."""
    polling = polling or Polling()
    token = parser.start(pdf, doc_id, source)
    waited = 0.0
    while True:
        out = parser.result(token, pdf, doc_id)
        if out is not None:
            return out
        if waited >= polling.timeout_seconds:
            raise ParseFailed(f"{parser.name}: no result for {doc_id} after {int(waited)} s")
        polling.sleep(polling.poll_seconds)
        waited += polling.poll_seconds


def get_parser(name: str, **kwargs: Any) -> Parser:
    """The parser called ``name``. Each one is imported only when asked for, so a function
    that runs our own parser needs no AWS client, and the reverse."""
    if name == "own":
        from agentic_reporting.data.ingest.parsers.own import OwnParser
        return OwnParser(**kwargs)
    if name == "textract":
        from agentic_reporting.data.ingest.parsers.textract import TextractParser
        return TextractParser(**kwargs)
    if name == "bda":
        from agentic_reporting.data.ingest.parsers.bda import BdaParser
        return BdaParser(**kwargs)
    raise ValueError(f"unknown parser {name!r}; one of {', '.join(PARSERS)}")
