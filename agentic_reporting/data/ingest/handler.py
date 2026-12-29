"""The ingestion function: one Lambda, one step per call. The state machine picks the step.

    {"step": "land", "bucket": "...", "key": "incoming/public/price_list.pdf", "size": 22705}
    {"step": "parse" | "describe_plan" | "chunk" | "check" | "index", "state": {...}}
    {"step": "describe_item", "state": {...}, "item": {...}}
    {"step": "describe_merge", "state": {...}, "results": [...]}
    {"step": "remove", "key": "incoming/public/price_list.pdf"}
    {"step": "fail", "state": {...}, "error": "Rejected", "cause": "..."}
    {"step": "door", "state": {...}}             has the sender and the virus verdict arrived? (ADR-0048)
    {"step": "note_scan", "bucket": "...", "key": "...", "version": "...", "verdict": "NO_THREATS_FOUND"}
    {"step": "person", "action": "held" | "release" | "take-out" ... (decisions.ACTIONS)}
    {"Records": [...]}                           S3's own event: who signed an upload (ADR-0048)
    {"check": "imports"}                         every deploy: load everything, run nothing

Environment (set by Terraform, ``infra/modules/app/ingest.tf``):

    INGEST_STORE           s3://<artifacts bucket>/docs       where every layer keeps its files
    ARTIFACTS_BUCKET       the warehouse file lives there     (DATA_KEY, default data/adventureworks.sqlite)
    INGEST_PARSER          own | textract | bda               default own
    INGEST_VISION_MODEL    the caption and scan reader        a Bedrock model id with image input
    INGEST_SECOND_MODEL    the second reader of a scan        empty: the same model, larger picture
    INGEST_BDA_PROJECT_ARN / INGEST_BDA_PROFILE_ARN           only for INGEST_PARSER=bda
    EMBEDDER               titan                              must equal the chat's embedder
    DOC_INDEX_BUCKET       the S3 Vectors bucket              the index the chat searches (ADR-0041)
    DOCUMENT_SCREENING     on: the door, the model question and the hidden-text check
                           (ADR-0048). Then also needed: BUDGET_TABLE, SCREENING_DAILY_USD_CAP and
    INGEST_APPROVED_SENDERS                                   JSON: S3 principal id -> the sender's name

**Errors are names.** The state machine retries or stops by the exception's class name:
``Throttled`` and ``IndexBusy`` are retried with a pause; ``Rejected`` and ``ParseFailed`` go
straight to the ``fail`` step; anything else is retried twice, then fails. Every step is
idempotent, so a retry is always safe.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from agentic_reporting.core import jsonlines

CHECK_IMPORTS = ("agentic_reporting.data.ingest.steps", "agentic_reporting.data.ingest.parsers.own",
                 "agentic_reporting.data.ingest.parsers.textract",
                 "agentic_reporting.data.ingest.parsers.bda",
                 "agentic_reporting.data.ingest.describe", "agentic_reporting.data.ingest.indexer",
                 "agentic_reporting.data.doc_index", "agentic_reporting.agents.sales_chat.chat",
                 "agentic_reporting.data.ingest.doc_screen",
                 "agentic_reporting.data.ingest.clash", "agentic_reporting.data.ingest.decisions",
                 "agentic_reporting.data.ingest.hidden",
                 "pdfplumber", "pypdfium2", "PIL.Image")
STEPS = ("land", "parse", "describe_plan", "describe_item", "describe_merge", "chunk", "check",
         "index", "remove", "fail", "door", "note_scan", "person")

_SETTINGS: Any = None


def log(rec: dict[str, Any]) -> None:
    jsonlines.emit({"event": "ingest", **rec})


def check_imports() -> dict[str, Any]:
    """Load every module a step needs and render nothing: proof that the image can run them."""
    import importlib
    for name in CHECK_IMPORTS:
        importlib.import_module(name)
    import pypdfium2
    return {"ok": True, "check": "imports", "modules": list(CHECK_IMPORTS),
            "pdfium": str(getattr(pypdfium2, "PDFIUM_INFO", ""))}


def _warehouse(client: Any, work: Path) -> Path | None:
    """The warehouse file in /tmp (value names for the chunk stamps). None: no bucket set."""
    bucket = os.environ.get("ARTIFACTS_BUCKET")
    if not bucket:
        local = os.environ.get("INGEST_DB")
        return Path(local) if local else None
    key = os.environ.get("DATA_KEY", "data/adventureworks.sqlite")
    path = work / Path(key).name
    if not path.exists():
        work.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        client.download_file(bucket, key, str(part))
        os.replace(part, path)
    return path


def door_from_env(client: Any) -> Any:
    """The door, when document screening is on. An unreadable list is an error; an empty one approves
    nobody."""
    if os.environ.get("DOCUMENT_SCREENING") != "on":
        return None
    from agentic_reporting.data.ingest.door import Door
    approved = json.loads(os.environ.get("INGEST_APPROVED_SENDERS") or "{}")
    if not isinstance(approved, dict) or not all(isinstance(n, str) and n for n in approved.values()):
        raise ValueError("INGEST_APPROVED_SENDERS must be JSON: {principal id: name}")

    def fetch(bucket: str, key: str) -> tuple[bytes, str] | None:
        try:
            found = client.get_object(Bucket=bucket, Key=key)
        except client.exceptions.NoSuchKey:
            return None                          # deleted since: this run has nothing to do
        return found["Body"].read(), str(found.get("VersionId") or "")

    return Door(approved=approved, fetch=fetch)


def settings_from_env(client: Any = None) -> Any:
    from agentic_reporting.data.doc_index import open_index
    from agentic_reporting.data.embeddings import get_embedder
    from agentic_reporting.data.ingest import doc_screen, steps
    from agentic_reporting.data.ingest.describe import BedrockVision
    from agentic_reporting.data.ingest.parsers import Source
    from agentic_reporting.data.ingest.workspace import default_url, open_store
    if client is None:
        import boto3
        client = boto3.client("s3")
    work = Path(os.environ.get("INGEST_WORK", "/tmp/ingest"))
    store = open_store(default_url())
    prefix, folders = steps.load_folders()
    parser = os.environ.get("INGEST_PARSER", "own")
    options: dict[str, Any] = {}
    if parser == "bda":
        from agentic_reporting.data.ingest.parsers.bda import BdaProject
        bucket, base = getattr(store, "bucket", ""), getattr(store, "prefix", "")
        options = {"project": BdaProject(os.environ["INGEST_BDA_PROJECT_ARN"],
                                         os.environ["INGEST_BDA_PROFILE_ARN"],
                                         Source(bucket, base + "bda"))}
    second = os.environ.get("INGEST_SECOND_MODEL") or None

    def fetch(bucket: str, key: str) -> bytes:
        return client.get_object(Bucket=bucket, Key=key)["Body"].read()

    return steps.Settings(
        store=store, db=_warehouse(client, work),
        index=open_index(Path(os.environ.get("DATA_KEY", "data/adventureworks.sqlite")).stem,
                         get_embedder(os.environ.get("EMBEDDER") or "titan")),
        vision=BedrockVision(os.environ["INGEST_VISION_MODEL"]),
        second=BedrockVision(second) if second else None,
        parser=parser, parser_options=options, folders=folders, prefix=prefix,
        fetch=fetch, workdir=work, door=door_from_env(client),
        screen=doc_screen.from_env(os.environ.get, store))


def _settings(settings: Any) -> Any:
    """The given settings, else this process's own, built from the environment once."""
    global _SETTINGS
    if settings is not None:
        return settings
    if _SETTINGS is None:
        _SETTINGS = settings_from_env()
    return _SETTINGS


def _run_step(step: str, settings: Any, event: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    """Call the step's function with what that step takes from the event."""
    from agentic_reporting.data.ingest import decisions, door, steps
    if step == "door":
        return steps.wait_at_door(settings, state)
    if step == "note_scan":
        return door.note_scan(settings.store, event)
    if step == "person":
        return decisions.act(settings, event)
    if step == "land":
        return steps.land(settings, event)
    if step == "remove":
        return steps.remove(settings, event)
    if step == "describe_item":
        return steps.describe_item(settings, state, event["item"])
    if step == "describe_merge":
        return steps.describe_merge(settings, state, event.get("results"))
    if step == "fail":
        return steps.fail(settings, state, str(event.get("error", "")), _cause(event.get("cause")))
    return getattr(steps, step)(settings, state)


def handler(event: dict[str, Any] | None, context: Any = None, *, settings: Any = None) -> dict[str, Any]:
    event = event or {}
    if event.get("check") == "imports":
        return check_imports()
    if event.get("Event") == "s3:TestEvent":           # S3 sends one when the notification is made
        return {"ok": True, "status": "test event"}
    if "Records" in event:
        from agentic_reporting.data.ingest import door
        out = door.note_senders(_settings(settings).store, event["Records"])
        log({"step": "note_sender", **out})
        return out
    step = event.get("step")
    if step not in STEPS:
        raise ValueError(f"unknown step {step!r}; one of {', '.join(STEPS)}")
    settings = _settings(settings)
    state = event.get("state") or {}
    try:
        out = _run_step(str(step), settings, event, state)
    except Exception as e:
        log({"step": step, "doc_id": state.get("doc_id") or event.get("key"), "status": "error",
             "error": type(e).__name__, "message": str(e)[:300]})
        raise
    log({"step": step, "doc_id": out.get("doc_id"), "status": out.get("status"),
         **{k: out[k] for k in ("pending", "cost_usd") if k in out},
         **({"items": len(out["items"])} if "items" in out else {})})
    return out


def _cause(cause: Any) -> str:
    """Step Functions hands the failed step's error as a JSON string; keep its message."""
    if isinstance(cause, str):
        try:
            return str(json.loads(cause).get("errorMessage", cause))
        except (ValueError, AttributeError):
            return cause
    return "" if cause is None else json.dumps(cause)[:500]
