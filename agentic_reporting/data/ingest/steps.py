"""The six layers as steps. Each one reads files, writes files and returns a small state.

    land -> parse -> describe (plan, items, merge) -> chunk -> check -> index

The same functions run in two places:

* **The cloud.** A state machine calls one step per layer (``handler.py``). The state it
  carries is a few names and counts; the work itself is in the store (``workspace.py``).
* **A laptop and the tests.** ``run`` calls the steps one after another.

Rules every step keeps:

* **Idempotent.** A step's output is a file named after the content's hash. Running it twice
  writes the same file. A retry after a crash continues; it never doubles anything.
* **The newest upload wins.** ``land`` writes the file's hash into the document's record.
  A step that finds another hash there belongs to an older upload and stops (``superseded``).
* **A failed document changes nothing.** ``check`` leaves its result in the version's work
  folder; only ``index`` moves it to ``chunks/``, and puts the previous files back if the index
  cannot be written. Until then the document's previous version is still what the chat reads.
* **A version with nothing to show never replaces another live one.** ``index`` stops with
  ``NothingToPublish``, the record says ``not published``, and the run fails so that a person looks.
* **Limits are checked first.** Size, page count and picture count are capped before any paid
  call (``Limits``). A file over a cap is refused with the reason; it is not half-read.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from agentic_reporting.data.ingest import chunker, describe, door, indexer, publishing, screening
from agentic_reporting.data.ingest.blocked import is_blocked
from agentic_reporting.data.ingest.model import EVERYONE, SOURCE, ParseResult, Rejected, doc_id_of, sha256
from agentic_reporting.data.ingest.parsers import ParseFailed, Parser, Source, get_parser
from agentic_reporting.data.ingest.workspace import (
    JSON,
    Store,
    chunks_key,
    get_chunks,
    get_json,
    graph_key,
    image_key,
    put_chunks,
    put_json,
    put_quarantine,
    quarantine_key,
    record_key,
    work_key,
)

PIPELINE = "ingest-1"            # part of "is this file already done": bump it to redo everything
ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DOCUMENTS = ROOT / "specs" / "documents.yaml"
PDF = "application/pdf"
FAIL_STATUS = {"Rejected": "rejected", door.DoorRefused.__name__: "refused",
               publishing.NothingToPublish.__name__: "not published"}       # any other error: "failed"
PARSE_POLLS = 60                 # a managed parser job is asked this many times, then failed


@dataclass(frozen=True)
class Limits:
    max_bytes: int = 20 * 1024 * 1024
    max_pages: int = 60
    max_pictures: int = 80          # distinct pictures sent to the caption model per document
    max_scanned_pages: int = 10     # each costs two model reads


@dataclass
class Settings:
    """Everything a step needs. Built once per process (``handler.settings_from_env``)."""
    store: Store
    db: Path | None                              # the warehouse: the value names for the stamps
    index: Any                                   # doc_index.DocIndex: what the chat searches
    vision: describe.Vision
    second: describe.Vision | None = None
    parser: str = "own"
    parser_options: dict[str, Any] = field(default_factory=dict)
    folders: dict[str, list[str]] = field(default_factory=lambda: {"public": [EVERYONE]})
    prefix: str = "incoming/"
    limits: Limits = field(default_factory=Limits)
    fetch: Callable[[str, str], bytes] | None = None     # (bucket, key) -> the uploaded bytes
    workdir: Path | None = None
    screen: Any = None                           # doc_screen.DocumentScreen; None = off (ADR-0048)
    door: door.Door | None = None                # approved senders and the virus verdict; None = off

    def get_parser(self) -> Parser:
        return get_parser(self.parser, **self.parser_options)

    @property
    def pipeline(self) -> str:
        """Part of "is this file already done": screening on, off or changed means "do it again"."""
        return PIPELINE if self.screen is None else f"{PIPELINE}+screen-{self.screen.version}"


def load_folders(path: str | Path = DEFAULT_DOCUMENTS) -> tuple[str, dict[str, list[str]]]:
    """The upload prefix and ``folder -> readers`` from the governance list
    (``specs/documents.yaml``, the source of kind ``ingested``). A folder not listed there is
    refused: who may read a document is decided by where it is put, never by the file."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    for src in data.get("sources", []):
        if src.get("kind") == "ingested":
            if src["id"] != SOURCE:
                raise ValueError(f"the ingested source must have id {SOURCE!r}")
            folders = {str(k): [str(r) for r in v] for k, v in (src.get("folders") or {}).items()}
            if not folders or not all(folders.values()):
                raise ValueError("every ingest folder needs at least one reader")
            return str(src.get("prefix", "incoming/")), folders
    raise ValueError(f"{path}: no source of kind 'ingested'")


# --- helpers ---------------------------------------------------------------------------------

def _pdf(s: Settings, state: dict[str, Any]) -> bytes:
    data = s.store.get(work_key(state["doc_id"], state["sha"], "source.pdf"))
    if data is None:
        raise RuntimeError(f"{state['doc_id']}: the landed file is gone from the work folder")
    return data


def _superseded(s: Settings, state: dict[str, Any]) -> bool:
    if state.get("beside"):        # an earlier version, live again while a newer upload owns the record
        return False
    record = get_json(s.store, record_key(state["doc_id"])) or {}
    return record.get("sha") != state["sha"]


def _record(s: Settings, state: dict[str, Any], **update: Any) -> None:
    key = record_key(state["doc_id"])
    record = get_json(s.store, key) or {}
    if record.get("sha") != state["sha"]:
        return              # a newer upload owns the record now (or it was removed)
    put_json(s.store, key, {**record, **update, "updated_at": _now()})


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _parsed(s: Settings, state: dict[str, Any]) -> ParseResult:
    raw = s.store.get(work_key(state["doc_id"], state["sha"], "parsed.json"))
    if raw is None:
        raise RuntimeError(f"{state['doc_id']}: no parsed document; the parse step did not finish")
    from agentic_reporting.data.ingest.model import ParsedDoc
    doc = ParsedDoc.model_validate_json(raw)
    images: dict[str, bytes] = {}
    for e in doc.elements():
        if e.kind == "figure" and e.image and e.image not in images:
            png = s.store.get(image_key(e.image))
            if png is not None:
                images[e.image] = png
    return ParseResult(doc=doc, images=images)


def _title(result: ParseResult, doc_id: str) -> str:
    for e in result.doc.elements():
        if e.kind == "heading" and e.level == 1 and e.text.strip():
            return " ".join(e.text.split())[:120]
    return doc_id.replace("-", " ").capitalize()


def mentions_from(db: Path | None) -> Callable[[str], dict[str, list[str]]] | None:
    """``text -> {"Table.Column": [values]}`` from the warehouse's own value index: the same
    names the chat resolves in a question. Code finds them; no model extracts entities."""
    if db is None:
        return None
    from agentic_reporting.agents.sales_chat.chat import knowledge
    _, values = knowledge(db)

    def mentions(text: str) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for m in values.match(text):
            if m.value not in out.setdefault(m.column, []):
                out[m.column].append(m.value)
        return out
    return mentions


# --- layer 1: land ---------------------------------------------------------------------------

def wait_at_door(s: Settings, event: dict[str, Any]) -> dict[str, Any]:
    """Has the sender and the virus verdict arrived? ``pending`` true: ask again (ADR-0048)."""
    if s.door is None:
        return {**event, "pending": False}
    door.place_of(s.prefix, s.folders, str(event["key"]))
    return door.wait(s.store, s.door, event)


def land(s: Settings, event: dict[str, Any], data: bytes | None = None) -> dict[str, Any]:
    """Validate the upload, name it, and decide whether there is anything to do."""
    key = str(event["key"])
    folder, doc_id = door.place_of(s.prefix, s.folders, key)
    entry = door.receive(s, event, data)
    if entry is None:
        return {"doc_id": doc_id, "key": key, "status": "superseded"}
    data = entry.data
    door.check_type(key, data)
    pages = door.page_count(key, data, s.limits.max_pages)
    sha = sha256(data)
    if is_blocked(s.store, sha):
        raise door.DoorRefused(f"{key!r}: this very file was taken out before and is blocked")
    parser = s.get_parser().name
    state = {"doc_id": doc_id, "sha": sha, "key": key, "bucket": event.get("bucket", ""),
             "folder": folder, "readers": s.folders[folder], "pages": pages, "parser": parser,
             **entry.facts()}
    if s.door is not None:
        door.record_outcome(s.store, event, {"outcome": "let in", "sha": sha, **entry.facts()})
    record = get_json(s.store, record_key(doc_id)) or {}
    same = (record.get("sha"), record.get("parser"), record.get("pipeline"),
            record.get("readers")) == (sha, parser, s.pipeline, state["readers"])
    if same and record.get("status") == "indexed" and not event.get("force"):
        return {**state, "status": "unchanged"}
    s.store.put(work_key(doc_id, sha, "source.pdf"), data, PDF)
    put_json(s.store, record_key(doc_id), {
        "doc_id": doc_id, "sha": sha, "key": key, "folder": folder, "readers": state["readers"],
        "pages": pages, "bytes": len(data), "parser": parser, "pipeline": s.pipeline, **entry.facts(),
        "status": "running", "landed_at": _now(), "updated_at": _now(),
        "previous": {k: record[k] for k in ("sha", "status", "chunks") if k in record} or None})
    return {**state, "status": "new"}


# --- layer 2: parse --------------------------------------------------------------------------

def parse(s: Settings, state: dict[str, Any]) -> dict[str, Any]:
    """Start the parser, or ask a started job for its result. ``pending`` true: ask again."""
    doc_id, sha = state["doc_id"], state["sha"]
    done = get_json(s.store, work_key(doc_id, sha, "parse_stats.json"))
    if done is not None and done.get("parser") == state["parser"]:
        return {**state, "pending": False, "parse": done}
    parser = s.get_parser()
    pdf = _pdf(s, state)
    token = state.get("token")
    if token is None:
        source = None
        bucket, prefix = getattr(s.store, "bucket", None), getattr(s.store, "prefix", "")
        if bucket:
            source = Source(bucket, prefix + work_key(doc_id, sha, "source.pdf"))
        token = parser.start(pdf, doc_id, source)
    result = parser.result(token, pdf, doc_id)
    if result is None:
        polls = int(state.get("polls", 0)) + 1
        if polls > PARSE_POLLS:
            raise ParseFailed(f"{parser.name}: no result for {doc_id} after {polls} polls")
        return {**state, "pending": True, "token": token, "polls": polls}
    for image, png in result.images.items():
        if not s.store.exists(image_key(image)):
            s.store.put(image_key(image), png, "image/png")
    s.store.put(work_key(doc_id, sha, "parsed.json"),
                result.doc.model_dump_json().encode("utf-8"), JSON)
    elements = result.doc.elements()
    stats = {"parser": result.doc.parser, "pages": len(result.doc.pages),
             "elements": len(elements),
             "tables": sum(1 for e in elements if e.kind == "table"),
             "figures": sum(1 for e in elements if e.kind == "figure"),
             "pictures": len(result.images),
             "scanned_pages": sum(1 for p in result.doc.pages if p.kind == "scanned"),
             "cost_usd": result.doc.cost_usd, "seconds": result.doc.seconds,
             "notes": result.doc.notes[:20]}
    put_json(s.store, work_key(doc_id, sha, "parse_stats.json"), stats)
    out = {k: v for k, v in state.items() if k not in ("token", "polls")}
    return {**out, "pending": False, "parse": stats}


# --- layer 3: describe -----------------------------------------------------------------------

def describe_plan(s: Settings, state: dict[str, Any]) -> dict[str, Any]:
    """Every model call this document needs and the cache does not hold: one item per call.
    The state machine runs the items side by side; ``describe_merge`` then finds them cached."""
    parsed = _parsed(s, state)
    items = describe.plan(parsed, s.vision, s.store, s.second)
    # Every picture a model is shown counts once, whether for a caption or a second look.
    pictures = len({i["image"] for i in items if i["what"] in ("caption", "look")})
    pages = {i["page"] for i in items if i["what"] == "read"}
    if pictures > s.limits.max_pictures:
        raise Rejected(f"{state['doc_id']}: {pictures} new pictures, the limit is "
                       f"{s.limits.max_pictures}")
    if len(pages) > s.limits.max_scanned_pages:
        raise Rejected(f"{state['doc_id']}: {len(pages)} scanned pages, the limit is "
                       f"{s.limits.max_scanned_pages}")
    return {**state, "items": items}


def describe_item(s: Settings, state: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """One model call, into the cache. Raises ``describe.Throttled`` for the state machine's
    retry; any other failure is left for ``describe_merge`` to note (no caption, not confirmed)."""
    pdf = _pdf(s, state) if item["what"] == "read" else b""
    png = s.store.get(image_key(item["image"])) if item["what"] in ("caption", "look") else None
    return describe.warm(item, pdf, png, describe.Readers(s.vision, s.second), s.store)


def describe_merge(s: Settings, state: dict[str, Any],
                   results: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Run the describe layer over the whole document (cache hits where the items ran) and
    store what it found: captions, the pages as read, and which parts a second source confirmed."""
    doc_id, sha = state["doc_id"], state["sha"]
    parsed = _parsed(s, state)
    warmed = [r for r in (results or state.get("results") or []) if isinstance(r, dict)]
    failed = {str(k) for r in warmed for k in (r.get("failed") or [])}
    options = describe.DescribeOptions(second=s.second, skip=failed)
    out = describe.describe(parsed, _pdf(s, state), s.vision, s.store, options)
    cost = round(out.cost_usd + sum(float(r.get("cost_usd", 0)) for r in warmed), 8)
    calls = out.calls + sum(int(r.get("calls", 0)) for r in warmed)
    put_json(s.store, work_key(doc_id, sha, "described.json"), {
        "doc": out.doc.model_dump(mode="json"),
        "captions": {k: v.model_dump(mode="json") for k, v in out.captions.items()},
        "confirmed": sorted([p, i] for p, i in out.confirmed)})
    stats = {"captions": len(out.captions), "model_calls": calls, "cache_hits": out.cached,
             "cost_usd": cost, "vision_model": s.vision.model,
             "second_model": s.second.model if s.second else None, "notes": out.notes[:20]}
    return {**{k: v for k, v in state.items() if k not in ("items", "results")}, "describe": stats}


# --- layers 4 and 5: chunk and stamp, check --------------------------------------------------

def chunk(s: Settings, state: dict[str, Any]) -> dict[str, Any]:
    from agentic_reporting.data.ingest.model import Caption, ParsedDoc
    doc_id, sha = state["doc_id"], state["sha"]
    described = get_json(s.store, work_key(doc_id, sha, "described.json"))
    if described is None:
        raise RuntimeError(f"{doc_id}: nothing described; the describe step did not finish")
    doc = ParsedDoc.model_validate(described["doc"])
    captions = {k: Caption.model_validate(v) for k, v in described["captions"].items()}
    confirmed = {(int(p), int(i)) for p, i in described["confirmed"]}
    title = _title(ParseResult(doc=doc), doc_id)
    stamps = chunker.Stamps(readers=list(state["readers"]), mentions=mentions_from(s.db),
                            confirmed=confirmed)
    made = chunker.chunk(doc, captions, title=title, stamps=stamps)
    put_chunks(s.store, work_key(doc_id, sha, "chunks.jsonl"), made)
    kinds: dict[str, int] = {}
    for c in made:
        kinds[c.meta["kind"]] = kinds.get(c.meta["kind"], 0) + 1
    return {**state, "chunk": {"title": title, "chunks": len(made), "by_kind": kinds}}


def check(s: Settings, state: dict[str, Any]) -> dict[str, Any]:
    """The gate. What passes is kept; what fails is quarantined with its reason. Both stay in
    the version's work folder: ``index`` publishes them, so a failed build publishes nothing."""
    doc_id, sha = state["doc_id"], state["sha"]
    if _superseded(s, state):
        return {**state, "status": "superseded"}
    made = get_chunks(s.store, work_key(doc_id, sha, "chunks.jsonl"))
    reviewed = screening.review(s, state, made)
    kept, held = reviewed.kept, reviewed.held
    put_quarantine(s.store, work_key(doc_id, sha, "quarantine.jsonl"), held)
    put_chunks(s.store, work_key(doc_id, sha, "kept.jsonl"), kept)
    links = [{"chunk": c.id, "column": col, "value": v}
             for c in kept for col, vals in sorted((c.meta.get("mentions") or {}).items())
             for v in vals]
    import json
    s.store.put(work_key(doc_id, sha, "graph.jsonl"),
                "".join(json.dumps(x, sort_keys=True) + "\n" for x in links).encode("utf-8"),
                "application/x-ndjson")
    reasons: dict[str, int] = {}
    for q in held:
        reasons[q.reason] = reasons.get(q.reason, 0) + 1
    out = {**state, "check": {"kept": len(kept), "quarantined": len(held), "by_reason": reasons,
                              "graph_links": len(links)}}
    if reviewed.report:
        out["check"]["screen"] = reviewed.report
    return {**out, "status": "held", "clashes": reviewed.clashes} if reviewed.clashes else out


# --- layer 6: index --------------------------------------------------------------------------

def _done(state: dict[str, Any]) -> dict[str, Any]:
    """What the steps before ``index`` found, for the record."""
    checked = state.get("check", {})
    screened = {"screen": checked["screen"]} if "screen" in checked else {}
    return {"chunks": checked.get("kept"), "quarantined": checked.get("by_reason"),
            "parse": state.get("parse"), "describe": state.get("describe"), **screened}


def index(s: Settings, state: dict[str, Any]) -> dict[str, Any]:
    """Publish the checked version and bring the index in step with it (``publishing.swap_in``). If that
    fails, the document's previous files are put back, and the index follows those."""
    if state.get("status") == "superseded":
        return state
    if _superseded(s, state):              # a newer upload landed, or the file was deleted
        return {**state, "status": "superseded"}
    if state.get("status") == "held":      # it states numbers that are not ours: its owner decides
        _record(s, state, status="held", clashes=state["clashes"], **_done(state), error=None)
        return state
    doc_id, sha = state["doc_id"], state["sha"]
    from agentic_reporting.data.ingest.versions import bring_back  # it runs these very steps
    stats = publishing.swap_in(s.store, s.index, publishing.Swap(
        doc_id, sha, by_person=bool(state.get("by_person")), last_good=lambda: bring_back(s, doc_id)))
    if stats is None:                      # a person took this very file out in the meantime
        return {**state, "status": "superseded"}
    paid = [state.get("parse", {}), state.get("describe", {}), state.get("check", {}).get("screen", {})]
    cost = round(sum(float(p.get("cost_usd", 0)) for p in paid) + float(stats.get("embed_cost_usd", 0)), 6)
    if s.screen is not None:               # what "the last good version" means later (decisions.py)
        put_json(s.store, work_key(doc_id, sha, "published.json"), {
            "sha": sha, "key": state.get("key"), "readers": state.get("readers"),
            "version": state.get("version"), "at": _now()})
    _record(s, state, status="indexed", indexed_at=_now(), **_done(state),
            index={k: stats[k] for k in ("added", "updated", "deleted", "restamped", "unchanged",
                                         "embed_tokens", "embed_cost_usd", "embed_model",
                                         "chunks", "attempt")},
            cost_usd=cost, error=None)
    return {**state, "status": "indexed", "index": stats, "cost_usd": cost}


def remove(s: Settings, event: dict[str, Any]) -> dict[str, Any]:
    """The upload was deleted: take its chunks out of the index and keep a short record. Its earlier versions
    do not come back by themselves any more."""
    from agentic_reporting.data.ingest.versions import forget_good_versions
    doc_id = doc_id_of(str(event["key"]))
    record = get_json(s.store, record_key(doc_id)) or {}
    if record.get("key") not in (None, event["key"]):
        return {"doc_id": doc_id, "status": "kept"}        # another file owns this id now
    forget_good_versions(s, doc_id)
    for key in (chunks_key(doc_id), quarantine_key(doc_id), graph_key(doc_id)):
        s.store.delete(key)
    stats = indexer.publish(s.store, s.index, doc_id)
    put_json(s.store, record_key(doc_id), {"doc_id": doc_id, "key": event["key"],
                                           "status": "removed", "updated_at": _now()})
    return {"doc_id": doc_id, "status": "removed", "index": stats}


def fail(s: Settings, state: dict[str, Any], error: str, cause: str = "") -> dict[str, Any]:
    """A step gave up. Say so on the record; the previous version stays in the index."""
    status = FAIL_STATUS.get(error, "failed")
    if state.get("doc_id") and state.get("sha"):
        found = _done(state) if error == publishing.NothingToPublish.__name__ else {}
        _record(s, state, status=status, error={"name": error, "cause": cause[:500]}, **found)
    elif s.door is not None:               # refused before it had a record: the door keeps the trail
        door.record_outcome(s.store, state, {"outcome": status, "error": error, "cause": cause[:500]})
    return {**state, "status": status, "error": error, "cause": cause[:500]}


# --- all of it, in one process ---------------------------------------------------------------

def run(s: Settings, key: str, data: bytes, *, force: bool = False) -> dict[str, Any]:
    """One file through every layer, here and now (a laptop, the tests, the eval)."""
    try:
        state = land(s, {"key": key, "bucket": "", "force": force}, data)
    except Rejected as e:
        return {"key": key, "status": "rejected", "error": type(e).__name__, "cause": str(e)}
    if state["status"] in ("unchanged", "superseded"):
        return state
    try:
        state = parse(s, state)
        while state.get("pending"):
            time.sleep(float(s.parser_options.get("poll_seconds", 3.0)))
            state = parse(s, state)
        state = describe_plan(s, state)
        results = [describe_item(s, state, item) for item in state["items"]]
        state = describe_merge(s, state, results)
        state = chunk(s, state)
        state = check(s, state)
        return index(s, state)
    except Rejected as e:
        return fail(s, state, type(e).__name__, str(e))
    except Exception as e:  # noqa: BLE001  the record must say what broke; then the caller sees it
        fail(s, state, type(e).__name__, str(e))
        raise
