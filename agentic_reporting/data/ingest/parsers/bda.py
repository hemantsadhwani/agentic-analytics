"""Bedrock Data Automation as a parser (ADR-0038): invoke a project, poll it, map its standard output.

    parser = BdaParser(BdaProject(project_arn, profile_arn, Source("aref-dev-docs", "bda-out")))
    token = parser.start(pdf, "price-list", Source("aref-dev-docs", "incoming/price_list.pdf"))
    result = parser.result(token, pdf, "price-list")         # None while the job runs

Data Automation reads the file from S3 and writes its answer back to S3: a ``job_metadata.json``
that points at one ``result.json`` per segment (the "standard output"). The result lists
elements (TEXT, TABLE, FIGURE) with Markdown text, page fractions as boxes, and a reading order
per page. ``from_result`` turns that into the same ``ParsedDoc`` our own parser returns. It is
pure: the bench runs it on the outputs saved in ``eval/results/ingest_raw/``.

**How the elements map.**

* A title or section header is a heading; its level is the number of ``#`` in its Markdown
  (at most 3). Paragraphs, lists, headers and footers are text (the chunker removes repeated
  page furniture later); a bare page number is dropped. Markdown is undone: ``#``, ``*``
  emphasis, backslash escapes, HTML entities, ``<br>``.
* A table is its Markdown pipe table: ``headers`` (or the first Markdown row) is the header,
  the other rows the body. A row whose first cell alone holds text is already a group row.
* A figure keeps the service's own description (``summary``) as its text, marked ``read_by``
  ``model``: a model wrote it, and it can be wrong. On the sample catalogue it calls the
  Mountain-200 photo "the Mountain-400-W model". We map what the service said and never correct
  it; the describe layer and the checks treat it as a claim. The PNG is cropped from OUR
  rendering of the page, never fetched from the service's ``crop_images``.
* A figure's ``title`` is text the service read off the page next to the picture (often the
  product name, which then appears nowhere else in its output), so it is kept as a text element
  just before the figure, ``read_by`` ``ocr``.

**Who read it.** The service reads pixels, even on a born-digital page: text and tables are
``read_by`` ``ocr``; the describe layer confirms their numbers against the file's text layer.

**Price.** ``price_per_page`` defaults to 0.01 USD: the Mumbai list price for standard output,
read on 16 Dec 2026. ``boto3`` is imported only when no client is given.
"""

from __future__ import annotations

import html
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from agentic_reporting.data.ingest.model import Element, ParseResult
from agentic_reporting.data.ingest.parsers import ParseFailed, Source
from agentic_reporting.data.ingest.parsers.textract import Draft, ParseRun, assemble, squash, to_box

WAITING = {"Created", "InProgress"}
FAILED = {"ServiceError", "ClientError"}
HEADING_LEVEL = {"TITLE": 1, "SECTION_HEADER": 2}
FURNITURE = {"HEADER", "FOOTER", "PAGE_NUMBER"}
_EMPHASIS = re.compile(r"(\*{1,3})(?=\S)(.+?)(?<=\S)\1")
_ESCAPE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!|<>~])")
_BREAK = re.compile(r"<br\s*/?>", re.IGNORECASE)
_SEPARATOR = re.compile(r":?-{3,}:?")
_QUOTES = {('"', '"'), ("'", "'"), ("“", "”"), ("‘", "’")}


@dataclass(frozen=True)
class BdaProject:
    """Where a job runs: the Data Automation project and profile, the S3 place its answer is
    written to, and the region (None: the client's default)."""
    project_arn: str
    profile_arn: str
    output: Source
    region: str | None = None


class BdaParser:
    name = "bda@1"

    def __init__(self, project: BdaProject, client: Any = None, s3: Any = None,
                 price_per_page: float = 0.01, *, clock: Callable[[], float] = time.time) -> None:
        self.project = project
        self._client = client
        self._s3 = s3
        self.price_per_page = price_per_page
        self.clock = clock

    def _boto(self, service: str) -> Any:
        try:
            import boto3
        except ImportError as e:   # pragma: no cover
            raise ParseFailed("boto3 is not installed: pip install -e '.[ingest]'") from e
        return boto3.client(service, region_name=self.project.region)

    @property
    def client(self) -> Any:
        if self._client is None:
            self._client = self._boto("bedrock-data-automation-runtime")
        return self._client

    @property
    def s3(self) -> Any:
        if self._s3 is None:
            self._s3 = self._boto("s3")
        return self._s3

    def start(self, pdf: bytes, doc_id: str, source: Source | None = None) -> str:
        if source is None:
            raise ParseFailed("Data Automation reads the file from S3: give the parser its Source")
        output = self.project.output
        prefix = output.key.strip("/")
        out_uri = f"s3://{output.bucket}/{prefix + '/' if prefix else ''}{doc_id}"
        out = self.client.invoke_data_automation_async(
            inputConfiguration={"s3Uri": source.uri},
            outputConfiguration={"s3Uri": out_uri},
            dataAutomationConfiguration={"dataAutomationProjectArn": self.project.project_arn,
                                         "stage": "LIVE"},
            dataAutomationProfileArn=self.project.profile_arn)
        return json.dumps({"arn": out["invocationArn"], "t": self.clock()})

    def result(self, token: str, pdf: bytes, doc_id: str) -> ParseResult | None:
        state = json.loads(token)
        status = self.client.get_data_automation_status(invocationArn=state["arn"])
        kind = status.get("status")
        if kind in WAITING:
            return None
        if kind in FAILED:
            reason = status.get("errorMessage") or "no reason"
            raise ParseFailed(f"{status.get('errorType') or kind}: {reason}")
        if kind != "Success":
            raise ParseFailed(f"Data Automation job {state['arn']}: unexpected status {kind!r}")
        meta = self._read_json((status.get("outputConfiguration") or {}).get("s3Uri", ""))
        paths = [seg["standard_output_path"] for asset in meta.get("output_metadata") or []
                 for seg in asset.get("segment_metadata") or [] if seg.get("standard_output_path")]
        if not paths:
            raise ParseFailed(f"Data Automation job {state['arn']}: no standard output in its job metadata")
        results = [self._read_json(p) for p in paths]
        notes: list[str] = []
        merged = results[0]
        if len(results) > 1:
            merged = {**results[0], "elements": [e for r in results for e in r.get("elements") or []]}
            notes.append(f"Data Automation returned {len(results)} segments; "
                         "their pages were joined in order")
        return self.from_result(merged, pdf, doc_id, seconds=self.clock() - float(state["t"]), notes=notes)

    def _read_json(self, uri: str) -> dict[str, Any]:
        bucket, key = split_s3_uri(uri)
        return json.loads(self.s3.get_object(Bucket=bucket, Key=key)["Body"].read())

    def from_result(self, result_json: dict[str, Any], pdf: bytes, doc_id: str, *,
                    seconds: float = 0.0, notes: list[str] | None = None) -> ParseResult:
        """One standard-output ``result.json`` as a ``ParseResult``. Pure: no call, no clock."""
        notes = list(notes or [])
        placed: list[tuple[int, int, int, list[Draft]]] = []          # (page, reading order, index, drafts)
        for index, el in enumerate(result_json.get("elements") or []):
            spots = _spots(el)
            if not spots:
                notes.append(f"an element of type {el.get('type')} had no page; dropped")
                continue
            order = el.get("reading_order")
            order = int(order) if order is not None else index
            kind = el.get("type")
            if kind == "FIGURE":
                for i, (page, box) in enumerate(spots):
                    placed.append((page, order, index, _figure(el, page, box, first=i == 0)))
                continue
            page, box = spots[0]
            if len(spots) > 1:
                notes.append(f"page {page}: a {kind} element spans pages "
                             f"{[p for p, _ in spots]}; kept whole on page {page}")
            if kind == "TABLE":
                placed.append((page, order, index, _table(el, page, box, notes)))
            elif kind == "TEXT":
                placed.append((page, order, index, _text(el, page, box, notes)))
            else:
                text = _clean(_markdown(el))
                if text:
                    placed.append((page, order, index, [Draft(Element(kind="text", page=page, box=box,
                                                                      text=text, read_by="ocr"))]))
                notes.append(f"page {page}: unknown element type {kind} kept as text")
        drafts: dict[int, list[Draft]] = {}
        for page, _, _, found in sorted(placed, key=lambda x: (x[0], x[1], x[2])):
            drafts.setdefault(page, []).extend(found)
        return assemble(pdf, doc_id, drafts, ParseRun(self.name, self.price_per_page, seconds, notes))


def split_s3_uri(uri: str) -> tuple[str, str]:
    if not uri.startswith("s3://") or "/" not in uri[5:]:
        raise ParseFailed(f"not an S3 object URI: {uri!r}")
    bucket, key = uri[5:].split("/", 1)
    return bucket, key


# ---------------------------------------------------------------- one element

def _spots(el: dict[str, Any]) -> list[tuple[int, Any]]:
    """(1-based page, box) for each page the element lies on, in page order."""
    out: list[tuple[int, Any]] = []
    for loc in el.get("locations") or []:
        bb = loc.get("bounding_box")
        box = to_box(bb["left"], bb["top"], bb["width"], bb["height"]) if bb else None
        out.append((int(loc["page_index"]) + 1, box))
    if not out:
        out = [(int(p) + 1, None) for p in el.get("page_indices") or []]
    return sorted(out, key=lambda s: s[0])


def _markdown(el: dict[str, Any]) -> str:
    return ((el.get("representation") or {}).get("markdown") or "").strip()


def _clean(text: str, keep_lines: bool = False) -> str:
    """Markdown undone: emphasis, backslash escapes, HTML entities, ``<br>``; whitespace collapsed
    (line breaks kept when ``keep_lines``)."""
    text = _BREAK.sub(" ", text or "")
    for _ in range(2):
        text = _EMPHASIS.sub(r"\2", text)
    text = html.unescape(_ESCAPE.sub(r"\1", text))
    if keep_lines:
        return "\n".join(s for s in (squash(line) for line in text.splitlines()) if s)
    return squash(text)


def _text(el: dict[str, Any], page: int, box: Any, notes: list[str]) -> list[Draft]:
    sub = (el.get("sub_type") or "").upper()
    md = _markdown(el)
    if sub == "PAGE_NUMBER":
        return []
    if sub in HEADING_LEVEL:
        hashes = len(md) - len(md.lstrip("#"))
        level = min(hashes, 3) if hashes else HEADING_LEVEL.get(sub, 2)
        text = _clean(md[hashes:])
        return [Draft(Element(kind="heading", page=page, box=box, text=text, level=level,
                              read_by="ocr"))] if text else []
    text = _clean(md, keep_lines=sub in ("LIST", "KEY_VALUE"))
    if not text:
        return []
    return [Draft(Element(kind="text", page=page, box=box, text=text, read_by="ocr"),
                  furniture=sub in FURNITURE)]


def _split_row(line: str) -> list[str]:
    inner = line.strip()
    inner = inner[1:] if inner.startswith("|") else inner
    inner = inner[:-1] if inner.endswith("|") and not inner.endswith("\\|") else inner
    return [_clean(c) for c in re.split(r"(?<!\\)\|", inner)]


def _table(el: dict[str, Any], page: int, box: Any, notes: list[str]) -> list[Draft]:
    md = _markdown(el)
    rows = [_split_row(line) for line in md.splitlines() if line.strip().startswith("|")]
    rows = [r for r in rows if not (any(r) and all(_SEPARATOR.fullmatch(c) for c in r if c))]
    if not rows:
        text = _clean(md, keep_lines=True)
        notes.append(f"page {page}: a TABLE held no Markdown pipe table; kept as text")
        return [Draft(Element(kind="text", page=page, box=box, text=text, read_by="ocr"))] if text else []
    headers = [_clean(h) for h in el.get("headers") or []]
    header, body = rows[0], rows[1:]
    if headers and headers != header:
        notes.append(f"page {page}: the table's headers {headers} differ from its first Markdown row "
                     f"{header}; the headers were used")
        header = headers
    width = len(header)
    fixed: list[list[str]] = []
    for row in body:
        if len(row) > width:
            notes.append(f"page {page}: a table row had {len(row)} cells for {width} columns; "
                         "the extra cells were joined into the last")
            row = row[:width - 1] + [squash(" ".join(row[width - 1:]))]
        if not any(row):
            continue
        fixed.append(row + [""] * (width - len(row)))
    title = _clean(el.get("title") or "")
    out = [Draft(Element(kind="table", page=page, box=box, text=title, header=header, rows=fixed,
                         read_by="ocr"))]
    for footer in el.get("footers") or []:
        text = _clean(footer if isinstance(footer, str) else json.dumps(footer))
        if text:
            out.append(Draft(Element(kind="text", page=page, box=None, text=text, read_by="ocr")))
            notes.append(f"page {page}: a table footer was kept as text after its table")
    return out


def _summary(text: str) -> str:
    """The service's description of a picture, cleaned: surrounding quotes off, the
    ``<csv_data>`` block kept as plain lines, a leading ``Title: ...`` line kept."""
    text = (text or "").strip()
    while len(text) >= 2 and (text[0], text[-1]) in _QUOTES:
        text = text[1:-1].strip()
    text = re.sub(r"</?csv_data>", "\n", text)
    return _clean(text, keep_lines=True)


def _figure(el: dict[str, Any], page: int, box: Any, first: bool) -> list[Draft]:
    out: list[Draft] = []
    title = _clean(el.get("title") or "")
    if first and title:
        out.append(Draft(Element(kind="text", page=page, box=None, text=title, read_by="ocr")))
    text = _summary(el.get("summary") or "") if first else ""
    out.append(Draft(Element(kind="figure", page=page, box=box, text=text,
                             read_by="model" if text else "ocr")))
    return out
