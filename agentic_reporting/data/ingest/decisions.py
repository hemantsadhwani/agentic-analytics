"""What a person decides about documents: release, reject, take out, put back (ADR-0048).

    D="python -m agentic_reporting.data.ingest.decisions --function aref-dev-ingest"
    $D held price-list
    $D release price-list --text doc:price-list:p1:t6@<sha256> --by "Your name" --why "An example in a manual"
    $D texts --sha <sha256>                       # every text of a file, with the name to use
    $D take-out --sha <sha256> --text <name> --by "Your name" --why "It carries a planted order"

The command only calls the ingestion function; the function does the work with its own rights, so the
person needs no right on the store or the index. The actions:

* ``held``: what waits, every reason, every clash, and the uploads the door refused. It also takes a file
  name. Each text is printed the way a decision names it, ``id@sha256``, **with the words the pipeline
  read** (``shown.py``): the page itself may hide them.
* ``texts``: every text of a document's newest version, or of a file (``--sha``): name, words, live or held.
* ``release`` / ``reject``: one or more texts, or (``--document --sha``) a document that waits because of a
  clash. **A decision names what was seen**: a text by its sha256, a document by its file's sha256. A place
  alone is refused, because another version may have another text there. A text that was not held is
  refused too. A release counts for that text in that very file; it frees the text whatever held it, also
  personal data and unconfirmed numbers, so the answer repeats the reasons. ``held_again`` in the answer:
  the text was then read together with its neighbour, and that was held. Release it again to accept that
  too. A document release accepts the clashes that ``held`` shows and no later one.
* ``take-out``: a poisoned file that went live (``removal.py``). ``--text`` names its bad texts: these are
  blocked everywhere. ``--all-texts`` blocks every text of the file. Without either no text is blocked.
* ``unblock``: frees a blocked text, named in the document that waits for it or in the file (``--sha``).
* ``put-back``: one earlier version, named by the first 12 letters of its hash (``versions.py``).

Every decision is kept, with who and why. ``--by`` is typed by the person: a note, not proof.
"""

from __future__ import annotations

import argparse
import json
from typing import Any

from agentic_reporting.core.clock import iso_now_z as now
from agentic_reporting.data.documents import Chunk
from agentic_reporting.data.ingest import door, screening
from agentic_reporting.data.ingest.model import Rejected, doc_id_of
from agentic_reporting.data.ingest.removal import holders, pick, take_out, texts_of, unblock
from agentic_reporting.data.ingest.screen_question import join, text_hash
from agentic_reporting.data.ingest.shown import all_texts, as_shown, name_of, version_chunks, words
from agentic_reporting.data.ingest.versions import keep_in_history, put_back, run_again
from agentic_reporting.data.ingest.workspace import (
    check_doc_id,
    get_json,
    get_quarantine,
    put_json,
    record_key,
    work_key,
)

ACTIONS = ("held", "texts", "release", "reject", "take-out", "unblock", "put-back")


def _record_of(s: Any, doc_id: str) -> dict[str, Any]:
    record = get_json(s.store, record_key(doc_id))
    if not record or not record.get("sha"):
        raise Rejected(f"{doc_id}: no such document, or it was taken out")
    return record


def _texts(s: Any, record: dict[str, Any]) -> dict[str, Chunk]:
    """The texts of this version, by the text's id."""
    return {chunk.id: chunk for chunk in version_chunks(s, record["doc_id"], record["sha"])}


def _read_with(made: list[Chunk], joins: dict[str, list[str]]) -> dict[str, list[str]]:
    """For each text that was held together with a neighbour: that neighbour's words, by the text's id."""
    out: dict[str, list[str]] = {}
    for one, two in zip(made, made[1:], strict=False):
        both = text_hash(join(one.text, two.text, (one.title, two.title)))
        for text, other in ((one, two), (two, one)):
            if both in joins.get(text.id, []):
                out.setdefault(text.id, []).append(words(other.text))
    return out


# --- what waits ----------------------------------------------------------------------------------

def _waiting(s: Any, record: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The held texts of this version by name (``id@sha256``), each with every reason and its words."""
    made = _texts(s, record)
    items = [item for item in get_quarantine(s.store, work_key(record["doc_id"], record["sha"],
                                                               "quarantine.jsonl")) if item.id in made]
    beside = _read_with(list(made.values()), {q.id: q.meta.get("joins", []) for q in items})
    return {name_of(made[q.id]): {
        **as_shown(made[q.id]), "reason": q.reason, "detail": q.detail, "joins": q.meta.get("joins", []),
        **({"read_together_with": beside[q.id]} if q.id in beside else {})} for q in items}


def _public(item: dict[str, Any]) -> dict[str, Any]:
    """What a person is shown."""
    return {key: value for key, value in item.items() if key not in ("joins", "sha")}


def _noted(item: dict[str, Any]) -> dict[str, Any]:
    """What the history keeps: never the words."""
    return {key: item[key] for key in ("text", "reason", "detail", "title") if key in item}


def _all_clashes(s: Any, record: dict[str, Any]) -> list[dict[str, Any]]:
    return get_json(s.store, screening.clashes_key(record["doc_id"], record["sha"])) or []


def held(s: Any, doc_id: str) -> dict[str, Any]:
    """The held texts of the newest version, all its clashes, and the uploads refused at the door."""
    refused = door.refusals(s.store, doc_id)
    record = get_json(s.store, record_key(doc_id)) or {}
    if refused and not record.get("sha"):
        return {"doc_id": doc_id, "status": record.get("status", "never came in"), "refused_uploads": refused}
    record = _record_of(s, doc_id)
    return {"doc_id": doc_id, "sha": record["sha"], "status": record["status"],
            "clashes": _all_clashes(s, record) if record["status"] in ("held", "rejected") else [],
            "texts": [_public(item) for item in _waiting(s, record).values()], "refused_uploads": refused}


# --- release and reject ----------------------------------------------------------------------------

def _chosen_texts(s: Any, record: dict[str, Any], names: list[str]) -> list[dict[str, Any]]:
    """The named texts with their reasons. Only a text that is held in this very version, or one that a
    person already decided on in it (so a decision can be given again, or changed)."""
    waiting = _waiting(s, record)
    hashes = {text_id: chunk.hash for text_id, chunk in _texts(s, record).items()}
    texts = screening.decided(s.store, record["doc_id"], record["sha"]).get("texts") or {}
    out = []
    for name in names:
        text_id, _, sha = str(name).rpartition("@")
        if not sha or hashes.get(text_id) != sha:
            raise Rejected(f"{name!r} is not a text of the newest version. Look at what is held now, and "
                           "name the text as it is printed there: id@sha256")
        if name not in waiting and sha not in texts:
            raise Rejected(f"{name!r} is not held")
        before = {**texts.get(sha, {}), "text": name}
        now_held = waiting.get(name, {"joins": []})
        out.append({**before, **now_held, "sha": sha,
                    "joins": sorted({*before.get("joins", []), *now_held["joins"]})})
    return out


def _decide_texts(s: Any, record: dict[str, Any], event: dict[str, Any]) -> list[dict[str, Any]]:
    chosen = _chosen_texts(s, record, event["texts"])
    said = {"by": event["by"], "why": event["why"], "at": now()}
    texts = dict(screening.decided(s.store, record["doc_id"], record["sha"]).get("texts") or {})
    for item in chosen:
        texts[item["sha"]] = {"decision": event["action"], **said, "joins": item["joins"],
                              **{key: item[key] for key in ("reason", "detail") if key in item}}
    notes = [{"action": event["action"], **said, **_noted(item)} for item in chosen]
    keep_in_history(s, record["doc_id"], record["sha"], notes, texts=texts)
    return [_noted(item) for item in chosen]


def _decide_document(s: Any, record: dict[str, Any], event: dict[str, Any]) -> None:
    doc_id, clashes = record["doc_id"], _all_clashes(s, record)
    if event.get("sha") != record["sha"]:
        raise Rejected(f"{doc_id}: name the version you saw: --sha, as held prints it")
    if record["status"] not in ("held", "rejected") or not clashes:
        raise Rejected(f"{doc_id}: no clash is waiting for a decision. To remove a live file use take-out")
    said = {"by": event["by"], "why": event["why"], "at": now(), "clashes": clashes}
    keep_in_history(s, doc_id, record["sha"], [{"action": event["action"], "document": True, **said}],
                    document={"decision": event["action"], **said})


def decide(s: Any, event: dict[str, Any]) -> dict[str, Any]:
    """Keep a person's decision on texts or on the whole document, then act on it."""
    doc_id = check_doc_id(str(event["doc_id"]))
    if not event.get("by") or not event.get("why"):
        raise Rejected("a decision needs who (--by) and why (--why)")
    if s.screen is None:
        raise Rejected("document screening is off here: nothing can be released or rejected")
    record = _record_of(s, doc_id)
    if event.get("sha") and event["sha"] != record["sha"]:
        raise Rejected(f"{doc_id}: a newer version has landed; look at what is held again")
    if bool(event.get("texts")) == bool(event.get("document")):
        raise Rejected("name the texts, or the whole document, not both")
    if event.get("document"):
        _decide_document(s, record, event)
        if event["action"] == "reject":
            put_json(s.store, record_key(doc_id), {**record, "status": "rejected", "updated_at": now()})
            return {"doc_id": doc_id, "status": "rejected"}
        texts = []
    else:
        texts = _decide_texts(s, record, event)
    out = run_again(s, record)
    if out["status"] == "indexed":
        after = get_json(s.store, record_key(doc_id)) or {}
        put_json(s.store, record_key(doc_id), {k: v for k, v in after.items() if k != "clashes"})
    waiting = _waiting(s, record)
    return {"doc_id": doc_id, "texts": texts,
            "held_again": [_public(waiting[item["text"]]) for item in texts if item["text"] in waiting],
            **{key: out[key] for key in ("status", "note", "check", "clashes") if key in out}}


# --- by document or by file ---------------------------------------------------------------------------

def list_texts(s: Any, event: dict[str, Any]) -> dict[str, Any]:
    """Every text of a file (``sha``) or of a document's newest version."""
    if not event.get("doc_id"):
        sha = str(event.get("sha") or "")
        texts = [text for doc_id in holders(s, sha) for text in all_texts(s, doc_id, sha)]
        if not texts:
            raise Rejected("no text of such a file is kept. Give its whole sha256")
        return {"sha": sha, "texts": texts}
    record = _record_of(s, _document(event))
    return {"doc_id": record["doc_id"], "sha": record["sha"], "status": record["status"],
            "texts": all_texts(s, record["doc_id"], record["sha"])}


def free_texts(s: Any, event: dict[str, Any]) -> dict[str, Any]:
    """Unblock texts. Named in a document: its last two steps then run again, so they can go in at once."""
    said = {"by": str(event.get("by") or ""), "why": str(event.get("why") or "")}
    names = list(event.get("texts") or [])
    if not event.get("doc_id"):
        freed = unblock(s, pick(texts_of(s, str(event.get("sha") or "")), names), **said)
        return {"status": "unblocked", "unblocked": freed, "note": "upload the document again to show them"}
    record = _record_of(s, _document(event))
    made = {name_of(chunk): chunk for chunk in _texts(s, record).values()}
    freed = unblock(s, pick(made, names), **said)
    if record["status"] == "running":
        return {"doc_id": record["doc_id"], "status": "unblocked", "unblocked": freed}
    out = run_again(s, record)
    return {"doc_id": record["doc_id"], "status": out["status"], "unblocked": freed,
            "still_held": [_public(item) for item in _waiting(s, record).values() if item["text"] in names]}


# --- one door for all of them ------------------------------------------------------------------------

def _document(event: dict[str, Any]) -> str:
    """The document's id, also when the person gave its file name."""
    name = str(event["doc_id"])
    return check_doc_id(doc_id_of(name) if "." in name else name)


def act(s: Any, event: dict[str, Any]) -> dict[str, Any]:
    """The ingestion function's step ``person``: one of ``ACTIONS``."""
    action = event.get("action")
    if action == "held":
        return held(s, _document(event))
    if action == "texts":
        return list_texts(s, event)
    if action == "unblock":
        return free_texts(s, event)
    if action in ("release", "reject"):
        return decide(s, {**event, "doc_id": _document(event)})
    if action == "take-out":
        return take_out(s, event)
    if action == "put-back":
        return put_back(s, _document(event), str(event["version"]),
                        by=str(event.get("by") or ""), why=str(event.get("why") or ""))
    raise Rejected(f"unknown action {action!r}; one of {', '.join(ACTIONS)}")


# --- the command ---------------------------------------------------------------------------------------

def parse_args(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--function", required=True, help="the ingestion function, such as aref-dev-ingest")
    ap.add_argument("action", choices=ACTIONS)
    ap.add_argument("doc_id", nargs="?", help="the document's id, such as price-list, or its file name")
    ap.add_argument("--text", action="append", default=[],
                    help="a text as held prints it: id@sha256 (repeat for more)")
    ap.add_argument("--document", action="store_true", help="the whole document, held because of a clash")
    ap.add_argument("--all-texts", action="store_true",
                    help="take-out: block every text of the file, for every document, not only named ones")
    ap.add_argument("--sha", help="the whole sha256 of the file: needed for take-out and --document")
    ap.add_argument("--version", help="put-back: the first 12 letters of the version's sha256")
    ap.add_argument("--by", default="", help="your name")
    ap.add_argument("--why", default="", help="one sentence")
    args = ap.parse_args(argv)
    by_file = args.action == "take-out" or (args.action in ("texts", "unblock") and args.sha)
    if not by_file and not args.doc_id:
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
    answer = json.loads(reply["Payload"].read())
    print(json.dumps(answer, indent=1, ensure_ascii=False))  # noqa: T201  a command's answer is its output
    return 1 if reply.get("FunctionError") or answer.get("status") == "not published" else 0


if __name__ == "__main__":
    raise SystemExit(main())
