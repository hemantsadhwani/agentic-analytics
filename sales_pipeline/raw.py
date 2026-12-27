"""Raw: the exact copy of each file, and the list of files that arrived.

``land`` is the door. A file enters raw only if its sender is approved, its table is known and, for a
pinned source, its sha256 is one of the fixed ones. The same sales file twice: skipped. The same full
table again after a newer one: a new arrival, because the newest file is the table. A file that a
person withdrew and that is sent again: refused, so somebody hears of it.

What a person decided about a file is in ``decisions.py``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass

from sales_pipeline.contract import Contract
from sales_pipeline.decisions import UnknownTarget, decide, decisions, targets
from sales_pipeline.storage import Store, get_json, json_line
from samples.load_adventureworks import SHA256

__all__ = ["Landing", "RawFile", "Refused", "UnknownTarget", "decide", "decisions", "files_in_use", "land",
           "missing_files", "raw_files"]
INCOMING = "incoming/"
RECORDS = "ops/raw_files/"
ARRIVALS = "ops/arrivals/"          # one mark for each object already taken in
REFUSED = "ops/refused_files/"


class Refused(ValueError):
    """The file may not enter raw; the message says why."""


@dataclass(frozen=True)
class RawFile:
    """One arrival of a file. ``sequence`` orders the files of one run."""
    source_table: str
    sha256: str
    source: str
    file_name: str
    raw_key: str
    size_bytes: int
    arrived_at: str
    sequence: int

    @property
    def id(self) -> str:
        """The name a person uses in a decision: the same bytes always have the same name."""
        return f"{self.source_table}-{self.sha256}"

    @property
    def arrival(self) -> tuple[str, int, str]:
        return (self.arrived_at, self.sequence, self.id)


@dataclass
class Landing:
    """What one run found in ``incoming/``. ``newly_refused``: refused in this run for the first time."""
    landed: list[str]
    skipped: list[str]
    refused: list[dict[str, str]]
    newly_refused: list[dict[str, str]]


@dataclass(frozen=True)
class Incoming:
    """One object in ``incoming/``. A second object at the same key has another ``mark``."""
    key: str
    mark: str
    arrived_at: str
    sequence: int


def _source_and_table(contract: Contract, key: str) -> tuple[str, str]:
    """The sender and the table a key names: ``incoming/<source>/.../<Table>.csv``."""
    parts = key[len(INCOMING):].split("/")
    if len(parts) < 2 or parts[0] not in contract.sources:
        raise Refused(f"{parts[0]!r} is not an approved source")
    table, _, ending = parts[-1].rpartition(".")
    if ending != "csv" or contract.table_of_file(table) is None:
        raise Refused(f"{parts[-1]!r} is not a file of this pipeline")
    return parts[0], table


def _checked_bytes(store: Store, contract: Contract, key: str, source: str) -> bytes:
    """The file's bytes, if its size, its text and (for a pinned source) its hash are right."""
    limit = contract.limits.max_file_mb * 1024 * 1024
    if store.size(key) > limit:
        raise Refused(f"larger than {contract.limits.max_file_mb} MB")
    data = store.get(key) or b""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Refused("not UTF-8 text") from None
    if data.count(0) * 4 > len(data):   # UTF-16 without its mark: about every second byte is zero
        raise Refused("not UTF-8 text")
    if not text.strip():
        raise Refused("empty file")
    file_name = key.rsplit("/", 1)[-1]
    if contract.sources[source].pinned and hashlib.sha256(data).hexdigest() != SHA256.get(file_name):
        raise Refused("its sha256 is not the pinned one")
    return data


def _newest(store: Store, source_table: str) -> RawFile | None:
    return next((f for f in reversed(raw_files(store)) if f.source_table == source_table), None)


def _land_one(store: Store, contract: Contract, incoming: Incoming, withdrawn: set[str]) -> bool:
    """Copy one file into raw. False: it is here already."""
    source, table = _source_and_table(contract, incoming.key)
    whole = next(t.load == "whole" for t in contract.tables if table in t.files)
    if store.exists(f"{ARRIVALS}{incoming.mark}.json"):
        return False
    data = _checked_bytes(store, contract, incoming.key, source)
    digest = hashlib.sha256(data).hexdigest()
    raw_key = f"raw/{source}/{table}/{digest}/{table}.csv"
    record = RawFile(table, digest, source, f"{table}.csv", raw_key, len(data), incoming.arrived_at,
                     incoming.sequence)
    record_key, is_new = f"{RECORDS}{record.id}.json", True
    if store.exists(record_key):
        if record.id in withdrawn:
            raise Refused("a person withdrew this file; decide 'undecided' about it to take it in again")
        newest = _newest(store, table) if whole else None
        is_new = newest is not None and newest.id != record.id      # an older full table came back
        record_key = f"{RECORDS}{record.id}-{incoming.mark[:12]}.json"
    if is_new:
        store.write_new(raw_key, data)          # the copy first: a record always has its file
        is_new = store.write_new(record_key, json_line(asdict(record)))
    if whole or is_new:             # last: a run that dies before this line looks at the file once more
        mark = {"key": incoming.key, "file": record.id}
        store.write_new(f"{ARRIVALS}{incoming.mark}.json", json_line(mark))
    return is_new


def land(store: Store, contract: Contract, arrived_at: str) -> Landing:
    """Take in everything under ``incoming/``. Safe to repeat: each file lands once."""
    landing = Landing([], [], [], [])
    withdrawn = targets(store, "withdrawn")
    files = [key for key in store.keys(INCOMING) if not key.endswith("/")]      # "x/" is an empty folder
    for sequence, key in enumerate(files):
        mark = ""
        try:
            mark = hashlib.sha256(f"{key}\n{store.stamp(key)}".encode()).hexdigest()
            is_new = _land_one(store, contract, Incoming(key, mark, arrived_at, sequence),
                               withdrawn)
        except ValueError as error:          # Refused, or a key with characters no key may have
            refusal = {"key": key, "reason": str(error)}
            landing.refused.append(refusal)
            if _first_seen(store, refusal, mark, arrived_at) == arrived_at:
                landing.newly_refused.append(refusal)
            continue
        (landing.landed if is_new else landing.skipped).append(key)
    return landing


def _first_seen(store: Store, refusal: dict[str, str], mark: str, at: str) -> str:
    """Write the refusal down once, and say when that was."""
    name = hashlib.sha256(f"{refusal['key']}\n{mark}\n{refusal['reason']}".encode()).hexdigest()[:16]
    store.write_new(f"{REFUSED}{name}.json", json_line({**refusal, "first_seen": at}))
    return str((get_json(store, f"{REFUSED}{name}.json") or {}).get("first_seen", at))


def raw_files(store: Store) -> list[RawFile]:
    """Every arrival, oldest first. The same full table can be here more than once."""
    records = [RawFile(**json.loads(store.get(key) or b"{}")) for key in store.keys(RECORDS)]
    return sorted(records, key=lambda record: record.arrival)


def files_in_use(contract: Contract, files: Iterable[RawFile], withdrawn: set[str]) -> list[RawFile]:
    """The files the next version is made from: every sales file, the newest file of the other tables."""
    kept = [f for f in files if f.id not in withdrawn]
    newest = {f.source_table: f for f in kept}         # oldest first, so the last one wins
    out = []
    for raw_file in kept:
        table = contract.table_of_file(raw_file.source_table)
        if table and (table.load == "add" or newest[raw_file.source_table] is raw_file):
            out.append(raw_file)
    return out


def missing_files(contract: Contract, files: list[RawFile]) -> list[str]:
    """Source tables with no file yet. With one missing, the load waits."""
    have = {f.source_table for f in files}
    return [name for table in contract.tables for name in table.files if name not in have]
