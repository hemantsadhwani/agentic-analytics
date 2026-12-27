"""Raw: the exact copy of each file, and the list of files that arrived.

``land`` is the door. A file enters raw only if its sender is approved, its table is known and, for a
pinned source, its sha256 is one of the fixed ones. The same table and hash twice: skipped.

``decide`` keeps what a person decided: a file is ``withdrawn`` (left out of the next version; the
copy stays) or ``accepted`` (its unusual values are true); a version can be ``accepted`` too.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import Any

from sales_pipeline.contract import Contract
from sales_pipeline.storage import Store, get_json, json_line, put_json
from samples.load_adventureworks import SHA256

INCOMING = "incoming/"
RECORDS = "ops/raw_files/"
REFUSED = "ops/refused_files/"
DECISIONS = "ops/decisions/"
DECISION_KINDS = ("withdrawn", "accepted")


class Refused(ValueError):
    """The file may not enter raw; the message says why."""


@dataclass(frozen=True)
class RawFile:
    """One file that landed. ``sequence`` orders the files of one run."""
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
        return f"{self.source_table}-{self.sha256}"

    @property
    def arrival(self) -> tuple[str, int, str]:
        return (self.arrived_at, self.sequence, self.id)


@dataclass
class Landing:
    """What one run found in ``incoming/``."""
    landed: list[str]
    skipped: list[str]
    refused: list[dict[str, str]]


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
        data.decode("utf-8")
    except UnicodeDecodeError:
        raise Refused("not UTF-8 text") from None
    if not data.strip():
        raise Refused("empty file")
    file_name = key.rsplit("/", 1)[-1]
    if contract.sources[source].pinned and hashlib.sha256(data).hexdigest() != SHA256.get(file_name):
        raise Refused("its sha256 is not the pinned one")
    return data


def _land_one(store: Store, contract: Contract, key: str, arrived_at: str, sequence: int) -> bool:
    """Copy one file into raw. False: this table and hash landed before."""
    source, table = _source_and_table(contract, key)
    data = _checked_bytes(store, contract, key, source)
    digest = hashlib.sha256(data).hexdigest()
    record_key = f"{RECORDS}{table}-{digest}.json"
    if store.exists(record_key):
        return False
    raw_key = f"raw/{source}/{table}/{digest}/{table}.csv"
    store.write_new(raw_key, data)          # the copy first: a record always has its file
    record = RawFile(table, digest, source, f"{table}.csv", raw_key, len(data), arrived_at, sequence)
    return store.write_new(record_key, json_line(asdict(record)))


def land(store: Store, contract: Contract, arrived_at: str) -> Landing:
    """Take in everything under ``incoming/``. Safe to repeat: each file lands once."""
    landing = Landing([], [], [])
    files = [key for key in store.keys(INCOMING) if not key.endswith("/")]      # "x/" is an empty folder
    for sequence, key in enumerate(files):
        try:
            is_new = _land_one(store, contract, key, arrived_at, sequence)
        except ValueError as error:          # Refused, or a key with characters no key may have
            landing.refused.append({"key": key, "reason": str(error)})
            _keep_refusal(store, key, str(error), arrived_at)
            continue
        (landing.landed if is_new else landing.skipped).append(key)
    return landing


def _keep_refusal(store: Store, key: str, reason: str, at: str) -> None:
    name = hashlib.sha256(f"{key}\n{reason}".encode()).hexdigest()[:16]
    store.write_new(f"{REFUSED}{name}.json", json_line({"key": key, "reason": reason, "first_seen": at}))


def raw_files(store: Store) -> list[RawFile]:
    """Every file that ever landed, oldest first."""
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


def decide(store: Store, target: str, decision: str, **why: str) -> dict[str, Any]:
    """Keep a person's decision about a file (its id) or a version."""
    if decision not in DECISION_KINDS:
        raise ValueError(f"unknown decision {decision!r}; one of {', '.join(DECISION_KINDS)}")
    record = {"target": target, "decision": decision, **why}
    put_json(store, f"{DECISIONS}{target}.json", record)
    return record


def decisions(store: Store) -> dict[str, str]:
    """Target -> decision, for every decision on record."""
    records = [get_json(store, key) or {} for key in store.keys(DECISIONS)]
    return {r["target"]: r["decision"] for r in records if "target" in r}
