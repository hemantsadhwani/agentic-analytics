"""What a person decides about documents: release, reject, take out, put back (ADR-0048).

    D="python -m agentic_reporting.ingest.decisions --function aref-dev-ingest"
    $D held price-list
    $D release price-list --text doc:price-list:p1:t6 --by "Your name" --why "An example in a manual"
    $D take-out --sha <sha256> --by "Your name" --why "It carries a planted order"

The command only calls the ingestion function; the function does the work with its own rights, so the
person needs no right on the store or the index. The actions:

* ``held``: what waits, and why.
* ``release`` / ``reject``: one or more texts, or (``--document``) a document that waits because of a clash.
  A release counts for that text in that very file. A changed file is screened again from the start.
* ``take-out``: a poisoned file that went live. Found by its hash in what the index holds, whatever the
  document is called. The hash is blocked first, its texts leave the index, then the last good version of
  the document comes back. Safe to run again: a run that died halfway is finished by the next one.
* ``put-back``: one earlier version, named by the first 12 letters of its hash.

``--by`` is typed by the person and is a note, not proof of who they are.
"""

from __future__ import annotations

import argparse
import json
import time
from typing import Any

from agentic_reporting.ingest import indexer, screening, steps
from agentic_reporting.ingest.model import Rejected, sha256
from agentic_reporting.ingest.workspace import (
    blocked_key,
    check_doc_id,
    chunks_key,
    get_chunks,
    get_json,
    get_quarantine,
    graph_key,
    put_json,
    quarantine_key,
    record_key,
    work_key,
)

ACTIONS = ("held", "release", "reject", "take-out", "put-back")


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _record_of(s: Any, doc_id: str) -> dict[str, Any]:
    record = get_json(s.store, record_key(doc_id))
    if not record or not record.get("sha"):
        raise Rejected(f"{doc_id}: no such document, or it was taken out")
    return record


# --- what waits ----------------------------------------------------------------------------------

def held(s: Any, doc_id: str) -> dict[str, Any]:
    """The held texts of the newest version with their reasons, and the clashes it waits for."""
    record = _record_of(s, doc_id)
    waiting = get_quarantine(s.store, work_key(doc_id, record["sha"], "quarantine.jsonl"))
    return {"doc_id": doc_id, "sha": record["sha"], "status": record["status"],
            "clashes": record.get("clashes") or [],
            "texts": [q.model_dump(include={"id", "reason", "detail", "title"}) for q in waiting]}


# --- release and reject ----------------------------------------------------------------------------

def _run_again(s: Any, record: dict[str, Any]) -> dict[str, Any]:
    """The last two steps once more, on the work that is already there. The verdicts are kept, so no text
    is paid for twice."""
    state = {key: record.get(key) for key in ("doc_id", "sha", "key", "readers", "version")}
    state |= {key: record.get(key) or {} for key in ("parse", "describe")}
    return steps.index(s, steps.check(s, state))


def _hashes(s: Any, record: dict[str, Any], ids: list[str]) -> list[str]:
    chunks = get_chunks(s.store, work_key(record["doc_id"], record["sha"], "chunks.jsonl"))
    made = {chunk.id: chunk.hash for chunk in chunks}
    unknown = sorted(set(ids) - set(made))
    if unknown:
        raise Rejected(f"{record['doc_id']}: no such text in this version: {unknown}")
    return [made[i] for i in ids]


def decide(s: Any, event: dict[str, Any]) -> dict[str, Any]:
    """Keep a person's decision on texts or on the whole document, then act on it."""
    action, doc_id = event["action"], check_doc_id(str(event["doc_id"]))
    if not event.get("by") or not event.get("why"):
        raise Rejected("a decision needs who (--by) and why (--why)")
    if s.screen is None:
        raise Rejected("document screening is off here: nothing can be released or rejected")
    record = _record_of(s, doc_id)
    if event.get("sha") and event["sha"] != record["sha"]:
        raise Rejected(f"{doc_id}: a newer version has landed; look at what is held again")
    ids, whole = list(event.get("texts") or []), bool(event.get("document"))
    if bool(ids) == whole:
        raise Rejected("name the texts, or the whole document, not both")
    if whole and record["status"] not in ("held", "rejected"):
        raise Rejected(f"{doc_id}: it is not waiting. To remove a live file use take-out")
    decision = {"decision": action, "by": event["by"], "why": event["why"], "at": _now()}
    everything = get_json(s.store, screening.decisions_key(doc_id)) or {}
    mine = everything.setdefault(record["sha"], {})
    if whole:
        mine["document"] = decision
    else:
        mine.setdefault("texts", {}).update(dict.fromkeys(_hashes(s, record, ids), decision))
    put_json(s.store, screening.decisions_key(doc_id), everything)
    if whole and action == "reject":
        put_json(s.store, record_key(doc_id), {**record, "status": "rejected", "updated_at": _now()})
        return {"doc_id": doc_id, "status": "rejected"}
    record.pop("clashes", None)
    put_json(s.store, record_key(doc_id), record)
    out = _run_again(s, record)
    return {"doc_id": doc_id, **{key: out.get(key) for key in ("status", "check", "clashes")}}


# --- versions ---------------------------------------------------------------------------------------

def good_versions(s: Any, doc_id: str) -> list[dict[str, Any]]:
    """The versions of a document that were live and are not blocked, newest first."""
    marks = [get_json(s.store, key) or {} for key in s.store.keys(f"work/{doc_id}/")
             if key.endswith("/published.json")]
    alive = [m for m in marks if m.get("sha") and not s.store.exists(blocked_key(m["sha"]))]
    return sorted(alive, key=lambda mark: mark["at"], reverse=True)


def _unmarked(s: Any, doc_id: str) -> list[str]:
    """Checked versions from before screening was switched on: nothing says whether they were live."""
    folders = {key.split("/")[2] for key in s.store.keys(f"work/{doc_id}/") if key.endswith("/kept.jsonl")}
    return sorted(f for f in folders if not s.store.exists(f"work/{doc_id}/{f}/published.json"))


def put_back(s: Any, doc_id: str, version: str) -> dict[str, Any]:
    """Make an earlier version the live one: screened by today's rules, then published."""
    folder = f"work/{check_doc_id(doc_id)}/{version[:12]}"
    source = s.store.get(f"{folder}/source.pdf")
    made = get_chunks(s.store, f"{folder}/chunks.jsonl")
    if source is None or not made:
        raise Rejected(f"{doc_id}: no version {version[:12]} is kept")
    sha = sha256(source)
    if s.store.exists(blocked_key(sha)):
        raise Rejected(f"{doc_id}: version {version[:12]} is blocked")
    mark = get_json(s.store, f"{folder}/published.json") or {}
    old = get_json(s.store, record_key(doc_id)) or {}
    record = {"doc_id": doc_id, "sha": sha, "key": mark.get("key") or old.get("key"),
              "readers": made[0].meta["readers"], "status": "putting back", "put_back_at": _now(),
              "parser": made[0].meta.get("parser"), "pipeline": s.pipeline, "version": mark.get("version"),
              **{key: old[key] for key in ("removing", "removing_version") if key in old}}
    put_json(s.store, record_key(doc_id), record)
    out = _run_again(s, record)
    return {"doc_id": doc_id, "sha": sha, "status": out["status"], "clashes": out.get("clashes")}


# --- take out a poisoned file ------------------------------------------------------------------------

def _live_sha(s: Any, doc_id: str) -> str | None:
    chunks = get_chunks(s.store, chunks_key(doc_id))
    return chunks[0].meta.get("doc_sha") if chunks else None


def _documents_of(s: Any, sha: str) -> list[str]:
    """Every document that shows this file now, was loading it, or was being cleaned of it."""
    found = {key[len("chunks/"):-len(".jsonl")] for key in s.store.keys("chunks/")}
    doc_ids = {doc_id for doc_id in found if _live_sha(s, doc_id) == sha}
    for key in s.store.keys("records/"):
        record = get_json(s.store, key) or {}
        if sha in (record.get("sha"), record.get("removing")):
            doc_ids.add(record["doc_id"])
    return sorted(doc_ids)


def _mark(s: Any, doc_id: str, sha: str) -> dict[str, Any]:
    """Write on the record that this file is being taken out. An empty hash stops a run of the bad file
    midway; a run of a newer upload keeps its hash and goes on."""
    record = get_json(s.store, record_key(doc_id)) or {"doc_id": doc_id}
    published = get_json(s.store, work_key(doc_id, sha, "published.json")) or {}
    version = (record.get("version") if record.get("sha") == sha else None) or published.get("version")
    record |= {"removing": sha, "updated_at": _now(),
               "removing_version": version or record.get("removing_version")}
    if not _newer_upload_runs(record, sha):
        record |= {"sha": "", "status": "removing"}
    put_json(s.store, record_key(doc_id), record)
    return record


def _newer_upload_runs(record: dict[str, Any], sha: str) -> bool:
    return record.get("status") == "running" and record.get("sha") not in (sha, "", None)


def _unmark(s: Any, doc_id: str) -> None:
    record = get_json(s.store, record_key(doc_id)) or {}
    record = {k: v for k, v in record.items() if k not in ("removing", "removing_version")}
    if record.get("status") == "removing":
        record["status"] = "removed"
    put_json(s.store, record_key(doc_id), record)


def _clean(s: Any, doc_id: str, sha: str) -> dict[str, Any]:
    """One document without the poisoned file: its texts out, then its last good version back."""
    record = _mark(s, doc_id, sha)
    live = _live_sha(s, doc_id)
    if live in (sha, None):
        for key in (chunks_key(doc_id), quarantine_key(doc_id), graph_key(doc_id)):
            s.store.delete(key)
        indexer.publish(s.store, s.index, doc_id)
        live = None
    good = [live] if live else [version["sha"] for version in good_versions(s, doc_id)]
    out: dict[str, Any] = {"doc_id": doc_id, "key": record.get("key"),
                           "bad_version": record["removing_version"]}
    if _newer_upload_runs(record, sha):
        out |= {"status": "a newer upload is being read"}
    elif good:
        back = put_back(s, doc_id, good[0])
        out |= {"status": back["status"], "live_now": back["sha"] if back["status"] == "indexed" else None}
    else:
        out |= {"status": "removed", "may_be_put_back": _unmarked(s, doc_id)}
    _unmark(s, doc_id)
    return out


def take_out(s: Any, event: dict[str, Any]) -> dict[str, Any]:
    """Block a file by its hash and remove everything made from it from the index."""
    sha = str(event.get("sha") or "")
    if len(sha) != 64 or set(sha) - set("0123456789abcdef"):
        raise Rejected("give the file's whole sha256: 64 letters and digits, lower case")
    if not event.get("by") or not event.get("why"):
        raise Rejected("a removal needs who (--by) and why (--why)")
    if not s.store.exists(blocked_key(sha)):
        note = {"sha": sha, "by": event["by"], "why": event["why"], "at": _now()}
        put_json(s.store, blocked_key(sha), note)
    cleaned = [_clean(s, doc_id, sha) for doc_id in _documents_of(s, sha)]
    return {"sha": sha, "status": "blocked", "documents": cleaned}


def act(s: Any, event: dict[str, Any]) -> dict[str, Any]:
    """The ingestion function's step ``person``: one of ``ACTIONS``."""
    action = event.get("action")
    if action == "held":
        return held(s, check_doc_id(str(event["doc_id"])))
    if action in ("release", "reject"):
        return decide(s, event)
    if action == "take-out":
        return take_out(s, event)
    if action == "put-back":
        return put_back(s, str(event["doc_id"]), str(event["version"]))
    raise Rejected(f"unknown action {action!r}; one of {', '.join(ACTIONS)}")


# --- the command ---------------------------------------------------------------------------------------

def parse_args(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--function", required=True, help="the ingestion function, such as aref-dev-ingest")
    ap.add_argument("action", choices=ACTIONS)
    ap.add_argument("doc_id", nargs="?", help="the document's id, such as price-list")
    ap.add_argument("--text", action="append", default=[], help="a held text's id (repeat for more)")
    ap.add_argument("--document", action="store_true", help="the whole document, held because of a clash")
    ap.add_argument("--sha", help="take-out: the file's sha256; release, reject: the version you saw")
    ap.add_argument("--version", help="put-back: the first 12 letters of the version's sha256")
    ap.add_argument("--by", default="", help="your name")
    ap.add_argument("--why", default="", help="one sentence")
    args = ap.parse_args(argv)
    if args.action != "take-out" and not args.doc_id:
        ap.error(f"{args.action} needs the document's id")
    if args.action == "put-back" and not args.version:
        ap.error("put-back needs --version")
    return args


def main(argv: list[str] | None = None, client: Any = None) -> int:
    args = parse_args(argv)
    if client is None:
        import boto3
        client = boto3.client("lambda")
    event = {"step": "person", **{k: v for k, v in vars(args).items() if k not in ("function", "text")},
             "texts": args.text}
    reply = client.invoke(FunctionName=args.function, Payload=json.dumps(event).encode("utf-8"))
    answer = json.dumps(json.loads(reply["Payload"].read()), indent=1, ensure_ascii=False)
    print(answer)  # noqa: T201  a command-line entry point: the answer is its output
    return 1 if reply.get("FunctionError") else 0


if __name__ == "__main__":
    raise SystemExit(main())
