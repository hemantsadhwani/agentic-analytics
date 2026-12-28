"""The typed parts that cross the ingestion layers (ADR-0038). No logic that calls anything.

    file -> parse -> ParsedDoc -> describe -> Caption / PageRead -> chunk -> documents.Chunk
         -> check -> kept + quarantined -> index

Every parser (our own, Textract, Bedrock Data Automation) returns the same ``ParsedDoc``, so the
layers after it do not know which one ran, and the three can be measured on the same pages.

**Who read the text** travels with every element (``read_by``):

* ``code``: the letters were in the file (a born-digital PDF). Nothing guessed them.
* ``ocr``: a managed OCR service read them from pixels.
* ``model``: a vision model read them from pixels.

A number that was not read by ``code`` is a claim, not a fact: the answer checker trusts numbers
in cited text, so such a number must be confirmed by a second, independent read before its
chunk may be indexed (``ingest.checks``).

**Boxes** are fractions of the page, origin top-left: ``(x0, top, x1, bottom)``, each 0..1.
A parser that knows no box gives ``None``.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any, Literal

from pydantic import BaseModel, Field

Box = tuple[float, float, float, float]
ReadBy = Literal["code", "ocr", "model"]
ElementKind = Literal["heading", "text", "table", "figure"]
PageKind = Literal["digital", "scanned"]
FigureKind = Literal["photo", "chart", "diagram", "logo", "placeholder", "text", "other"]

# The chunk source id of every ingested document (listed in specs/documents.yaml).
SOURCE = "doc"
# What ``meta["readers"]`` holds when everybody signed in may read a chunk.
EVERYONE = "all"


class Rejected(ValueError):
    """The file is refused (wrong place, wrong type, over a cap, a sender we do not know). Not retried,
    nothing indexed."""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def doc_id_of(key: str) -> str:
    """A stable id from an object key or file name: ``incoming/public/Price List.pdf`` ->
    ``price-list``. The folder is not part of it: moving a file keeps its id."""
    name = key.replace("\\", "/").rsplit("/", 1)[-1]
    stem = name.rsplit(".", 1)[0] if "." in name else name
    out = re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-")
    if not out:
        raise ValueError(f"no usable document id in {key!r}")
    return out


class Element(BaseModel):
    """One thing on a page, in reading order."""
    kind: ElementKind
    page: int                                  # 1-based
    box: Box | None = None
    text: str = ""                             # heading / text: the words. table: its title, if any.
    #                                            figure: a caption the PARSER supplied, if any
    level: int | None = None                   # heading: 1 (largest) .. 3
    header: list[str] = Field(default_factory=list)      # table: column names
    rows: list[list[str]] = Field(default_factory=list)  # table: body rows; a GROUP ROW has exactly
    #                                            one non-empty cell (a sub-heading inside the table)
    continued: bool = False                    # table: continues the table before it (page break)
    image: str | None = None                   # figure: sha256 of its PNG bytes (ParseResult.images)
    read_by: ReadBy = "code"


class Page(BaseModel):
    number: int                                # 1-based
    kind: PageKind                             # scanned: no text layer worth the name
    width: float                               # points
    height: float
    hash: str                                  # sha256 of what the page holds (text + image hashes):
    #                                            an unchanged page of a changed file is not redone
    image: str | None = None                   # sha256 of the rendered page PNG, when one was made
    elements: list[Element] = Field(default_factory=list)


class ParsedDoc(BaseModel):
    doc_id: str
    sha256: str                                # of the file's bytes
    parser: str                                # "own@1", "textract@1", "bda@1"
    pages: list[Page]
    cost_usd: float = 0.0
    seconds: float = 0.0
    notes: list[str] = Field(default_factory=list)

    def elements(self) -> list[Element]:
        return [e for p in self.pages for e in p.elements]


class ParseResult(BaseModel):
    """What a parser hands back: the document, and the PNG bytes of every picture it names."""
    doc: ParsedDoc
    images: dict[str, bytes] = Field(default_factory=dict)      # sha256 -> PNG bytes


class Usage(BaseModel):
    model: str = ""
    prompt_version: str = ""
    calls: int = 1                             # model calls behind these numbers (a retry is 2)
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0


class Caption(BaseModel):
    """A vision model's description of one picture. A claim, stamped with who made it."""
    image: str                                 # sha256 of the PNG
    kind: FigureKind
    caption: str                               # what is visible; no guesses, no instructions
    visible_text: str = ""                     # words printed in the picture, verbatim
    usage: Usage = Field(default_factory=Usage)


class PageRead(BaseModel):
    """A vision model's read of one scanned page: headings, text and tables, ``read_by`` model."""
    page: int
    image: str                                 # sha256 of the page PNG that was read
    elements: list[Element] = Field(default_factory=list)
    usage: Usage = Field(default_factory=Usage)


class Quarantined(BaseModel):
    """A chunk that failed a check. Stored with the reason, never indexed, never sent to a model."""
    id: str
    reason: Literal["injection", "pii", "unconfirmed_numbers", "taken_out", "hidden_text"]
    detail: str                                # masked: never the personal data itself
    title: str = ""
    meta: dict[str, Any] = Field(default_factory=dict)
