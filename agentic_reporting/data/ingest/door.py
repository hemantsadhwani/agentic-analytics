"""The door: what an upload must show before the pipeline opens it (ADR-0048).

    entry = admit(store, door, event)        # the bytes, who sent them, and the virus verdict

**File type, always on.** The name ends in ``.pdf``, the file starts like a PDF and a PDF reader opens it
(``place_of``, ``upload_bytes``, ``page_count``). A renamed program fails the second test.

**Sender and virus scan, when document screening is on.** Two facts arrive on their own, in any order, and
each is kept as a small file named after the exact upload (bucket, key and S3 version):

* ``sender.json``: who signed the upload. Amazon S3 itself writes this id into its event
  (``userIdentity.principalId``). The uploader cannot type it: it is not a tag, not a header and not part
  of the file. EventBridge's copy of the event names only the account, so S3 also sends its own event
  straight to the function. For a role the id is the role's; the session name after it is chosen by the
  caller, so it is dropped.
* ``scan.json``: the verdict of Amazon GuardDuty Malware Protection for S3, taken from its event. Its
  object tag (``GuardDutyMalwareScanStatus``) is NOT read: an uploader may set a tag of that name.

**Nothing is assumed.** The run waits for both. No verdict in time, or any verdict but
``NO_THREATS_FOUND``, means the file is not opened. The sender must be on the approved list, letter for
letter. An empty list approves nobody.

**A refusal that somebody must see** (an unknown sender, a virus, a file that was taken out before) is a
``DoorRefused``: the run ends as failed and the alarm rings. Every refusal is also kept under the document's
name, ``refused/<document>/``, with the sender's id, so nobody has to know a hash to find it.

**The bytes are the ones that were scanned.** If a newer upload has replaced the file in the meantime, this
run stops as ``superseded``: the newer upload has a run, a sender and a verdict of its own.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote_plus

from agentic_reporting.data.ingest.model import Rejected, doc_id_of
from agentic_reporting.data.ingest.workspace import Store, check_doc_id, get_json, put_json, refused_key

CLEAN_VERDICT = "NO_THREATS_FOUND"
REFUSED_VERDICTS = ("THREATS_FOUND", "UNSUPPORTED")       # an answer about the file
#                    anything else (ACCESS_DENIED, FAILED) is a scan that did not work: an outage
POLLS = 60                   # the state machine asks every 10 seconds: ten minutes in all


class DoorRefused(Rejected):
    """Refused, and a person should know today: the alarm rings."""


class NotYet(RuntimeError):
    """The sender or the virus verdict has not arrived."""


class DoorTimeout(RuntimeError):
    """They did not arrive in time. Treated as not clean: the file is not opened."""


class ScanFailed(RuntimeError):
    """The virus scan did not work (not the file's fault). The run fails and the alarm rings."""


@dataclass(frozen=True)
class Door:
    """``approved``: S3 principal id -> the sender's name. ``fetch``: (bucket, key) -> the current
    bytes and their S3 version, or None when the file is gone."""
    approved: dict[str, str]
    fetch: Callable[[str, str], tuple[bytes, str] | None]


@dataclass(frozen=True)
class Entry:
    """An upload that may come in. No sender and no version when the door is not switched on."""
    data: bytes
    sender: str | None = None
    version: str | None = None

    def facts(self) -> dict[str, str]:
        return {k: v for k, v in (("sender", self.sender), ("version", self.version)) if v}


# --- the file type: always on ----------------------------------------------------------------

def place_of(prefix: str, folders: dict[str, list[str]], key: str) -> tuple[str, str]:
    """The upload's folder and document id, or ``Rejected`` when the key is not a PDF in a
    listed folder under the upload prefix."""
    if not key.startswith(prefix):
        raise Rejected(f"{key!r} is not under {prefix!r}")
    folder, _, name = key[len(prefix):].partition("/")
    if folder not in folders or not name or "/" in name:
        raise Rejected(f"{key!r}: put the file in one of {sorted(folders)} under {prefix!r}")
    if not name.lower().endswith(".pdf"):
        raise Rejected(f"{key!r}: only PDF files are read")
    try:
        return folder, check_doc_id(doc_id_of(key))
    except ValueError as e:
        raise Rejected(f"{key!r}: {e}") from e


def check_size(key: str, size: Any, limit: int) -> None:
    if isinstance(size, int) and size > limit:
        raise Rejected(f"{key!r}: {size} bytes, the limit is {limit}")


def check_type(key: str, data: bytes) -> None:
    if not data.startswith(b"%PDF-"):
        raise Rejected(f"{key!r}: the file does not start like a PDF")


def page_count(key: str, data: bytes, limit: int) -> int:
    """The PDF's page count, or ``Rejected`` when it cannot be opened or is over the cap."""
    from agentic_reporting.data.ingest import pdfpages
    try:
        pages = pdfpages.page_count(data)
    except Exception as e:  # noqa: BLE001  pdfium has many ways to say "broken or locked"
        raise Rejected(f"{key!r}: the PDF cannot be opened ({type(e).__name__})") from e
    if not 1 <= pages <= limit:
        raise Rejected(f"{key!r}: {pages} pages, the limit is {limit}")
    return pages


# --- the two facts, as they arrive -----------------------------------------------------------

def _upload(bucket: str, key: str, version: str) -> str:
    """The name of one exact upload: a hash of its bucket, key and S3 version."""
    return hashlib.sha256(json.dumps([bucket, key, version]).encode("utf-8")).hexdigest()


def _fact_key(bucket: str, key: str, version: str, name: str) -> str:
    return f"door/{_upload(bucket, key, version)}/{name}.json"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def principal(raw: str) -> str:
    """S3's principal id without the ``AWS:`` in front and without a role's session name."""
    return raw.removeprefix("AWS:").partition(":")[0]


def note_senders(store: Store, records: list[dict[str, Any]]) -> dict[str, Any]:
    """S3's own event: keep who signed each upload. The same event twice writes the same file."""
    for record in records:
        if not str(record.get("eventName", "")).startswith("ObjectCreated"):
            continue
        found = record["s3"]
        key = unquote_plus(found["object"]["key"])           # S3 sends the key URL-encoded
        version = str(found["object"].get("versionId") or "")
        fact = {"key": key, "version": version, "at": record.get("eventTime"),
                "principal": principal(str((record.get("userIdentity") or {}).get("principalId") or ""))}
        put_json(store, _fact_key(found["bucket"]["name"], key, version, "sender"), fact)
    return {"status": "noted", "uploads": len(records)}


def note_scan(store: Store, event: dict[str, Any]) -> dict[str, Any]:
    """GuardDuty's verdict on one upload. A threat once found stays, whatever comes later."""
    where = _fact_key(str(event["bucket"]), str(event["key"]), str(event["version"]), "scan")
    known = get_json(store, where) or {}
    if known.get("verdict") != "THREATS_FOUND":
        put_json(store, where, {"key": event["key"], "version": event["version"],
                                "verdict": str(event["verdict"]), "at": _now()})
    return {"key": event["key"], "status": "noted", "verdict": event["verdict"]}


# --- the decision ----------------------------------------------------------------------------

def _check_sender(door: Door, key: str, sender: dict[str, Any] | None) -> str | None:
    if sender is None:
        return None
    name = door.approved.get(sender["principal"]) if sender["principal"] else None
    if name is None:
        raise DoorRefused(f"{key!r}: the sender is not on the approved list")
    return name


def _check_scan(key: str, scan: dict[str, Any] | None) -> bool:
    """True when the scan found nothing; False when there is no verdict yet."""
    if scan is None:
        return False
    if scan["verdict"] in REFUSED_VERDICTS:
        kind = DoorRefused if scan["verdict"] == "THREATS_FOUND" else Rejected
        raise kind(f"{key!r}: the virus scan said {scan['verdict']}")
    if scan["verdict"] != CLEAN_VERDICT:
        raise ScanFailed(f"{key!r}: the virus scan did not work ({scan['verdict']})")
    return True


def check_facts(store: Store, door: Door, event: dict[str, Any]) -> str:
    """The approved sender's name. ``Rejected`` as soon as one fact is bad; ``NotYet`` while one is
    missing."""
    bucket, key, version = str(event.get("bucket", "")), str(event["key"]), str(event.get("version") or "")
    if not version:
        raise Rejected(f"{key!r}: the upload names no S3 version, so nothing can vouch for it")
    name = _check_sender(door, key, get_json(store, _fact_key(bucket, key, version, "sender")))
    clean = _check_scan(key, get_json(store, _fact_key(bucket, key, version, "scan")))
    if name is None or not clean:
        missing = "the sender" if name is None else "the virus verdict"
        raise NotYet(f"{key!r}: {missing} has not arrived")
    return name


def wait(store: Store, door: Door, event: dict[str, Any]) -> dict[str, Any]:
    """The state machine's question, asked again after a pause while ``pending`` is true."""
    try:
        check_facts(store, door, event)
    except NotYet as e:
        polls = int(event.get("door_polls", 0)) + 1
        if polls > POLLS:
            raise DoorTimeout(f"{e}; the file is treated as not clean") from e
        return {**event, "pending": True, "door_polls": polls}
    return {**event, "pending": False}


def admit(store: Store, door: Door, event: dict[str, Any]) -> Entry | None:
    """The upload's bytes and sender, checked here again whatever ran before. None: a newer upload
    has replaced it, or it was deleted."""
    sender = check_facts(store, door, event)
    current = door.fetch(str(event["bucket"]), str(event["key"]))
    if current is None or current[1] != event["version"]:
        return None
    return Entry(data=current[0], sender=sender, version=current[1])


def receive(s: Any, event: dict[str, Any], data: bytes | None) -> Entry | None:
    """The uploaded file, not over the size cap. ``s`` is ``steps.Settings``. With the door on, only the
    bytes that it lets in; ``data`` given by hand does not get past it."""
    key, limit = str(event["key"]), s.limits.max_bytes
    check_size(key, event.get("size"), limit)
    if s.door is not None:
        entry = admit(s.store, s.door, event)
    elif data is not None:
        entry = Entry(data)
    elif s.fetch is None:
        raise RuntimeError("no way to fetch the upload: Settings.fetch is not set")
    else:
        entry = Entry(s.fetch(str(event.get("bucket", "")), key))
    if entry is not None:
        check_size(key, len(entry.data), limit)
    return entry


def record_outcome(store: Store, event: dict[str, Any], outcome: dict[str, Any]) -> None:
    """What the door decided about this upload, beside the two facts. A refusal is kept a second time
    under the document's name."""
    if not event.get("key") or not event.get("version"):
        return
    where = (str(event.get("bucket", "")), str(event["key"]), str(event["version"]))
    note = {"key": event["key"], "version": event["version"], "at": _now(), **outcome}
    put_json(store, _fact_key(*where, "outcome"), note)
    if "error" in outcome:
        sender = get_json(store, _fact_key(*where, "sender")) or {}
        put_json(store, refused_key(_name_of(where[1]), _upload(*where)),
                 {**note, "principal": sender.get("principal")})


def _name_of(key: str) -> str:
    """The document's name a key would have, also when the key is refused for its name."""
    try:
        return check_doc_id(doc_id_of(key))
    except ValueError:
        return "unnamed"


def refusals(store: Store, doc_id: str) -> list[dict[str, Any]]:
    """Every refused upload of this document, the newest first."""
    notes = [get_json(store, key) or {} for key in store.keys(refused_key(doc_id))]
    return sorted(notes, key=lambda note: note.get("at", ""), reverse=True)
