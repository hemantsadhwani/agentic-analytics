"""Going live: compare the new version with the live one, then move one pointer.

``gold/live.json`` names the live version. It is the only switch: every reader that needs all tables
of one moment reads it first. It is replaced only if nobody else replaced it since this run began,
so two runs at once can never undo each other. Old versions stay, so going back is one move too: see
``roll_back``, and ``rollback.py`` for how the bad data is kept out.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import asdict, dataclass, replace
from decimal import Decimal
from typing import Any

from sales_pipeline.contract import Contract
from sales_pipeline.decisions import DECISIONS, POINTER, VERSIONS, decisions
from sales_pipeline.parquet import read_table, table_key
from sales_pipeline.rollback import CannotRollBack, take_out_the_cause
from sales_pipeline.storage import Store, get_json, json_line

__all__ = ["CannotRollBack", "Change", "Live", "Pointer", "change_problem", "lost_rows", "read_pointer",
           "roll_back", "switch", "switch_problem", "totals"]
LostRow = tuple[Any, ...]           # the table and the row's id


@dataclass(frozen=True)
class Live:
    """What is live now. ``published`` lists every version that ever was."""
    version: str
    published_at: str
    run_id: str
    rows: int
    money: str
    published: tuple[str, ...] = ()


@dataclass(frozen=True)
class Pointer:
    """The live version as it was read, with the tag that proves it has not changed since."""
    live: Live | None
    tag: str


def read_pointer(store: Store) -> Pointer:
    data, tag = store.read_tagged(POINTER)
    if data is None:
        return Pointer(None, tag)
    record = json.loads(data)
    return Pointer(Live(**{**record, "published": tuple(record["published"])}), tag)


def totals(store: Store, version: str) -> tuple[int, Decimal]:
    """Rows and money of a stored version, from its own sales table."""
    amounts = read_table(store, table_key("gold", version, "fact_sales"), ["sales_amount"])["sales_amount"]
    return len(amounts), sum(amounts.to_pylist(), Decimal(0))


def change_problem(live: Live | None, rows: int, money: Decimal, limit: float) -> str:
    """Why the new version looks wrong beside the live one; empty when it does not."""
    if live is None:
        return ""
    for name, old, new in (("total sales", Decimal(live.money), money),
                           ("sales rows", Decimal(live.rows), Decimal(rows))):
        if old and abs(new - old) > abs(old) * Decimal(str(limit)):
            return f"{name} would go from {old} to {new}, more than the agreed {limit:.0%}"
    return ""


def switch(store: Store, seen: Pointer, new: Live) -> bool:
    """Move the pointer to ``new``. False: another run moved it after ``seen`` was read."""
    if seen.live is not None:
        new = replace(new, published=seen.live.published)
    new = replace(new, published=tuple(dict.fromkeys([*new.published, new.version])))
    return store.swap(POINTER, json_line(asdict(new)), seen.tag)


def lost_rows(store: Store, contract: Contract, live: str, new: str, withdrawn: set[str]) -> set[LostRow]:
    """The rows of the live version that the new one no longer has.

    Only tables that grow (``load: add``) are asked. A row of a file a person withdrew is not lost: it
    was taken out on purpose.
    """
    withdrawn_hashes = {file_id.rsplit("-", 1)[-1] for file_id in withdrawn}
    lost: set[LostRow] = set()
    for table in (t for t in contract.tables if t.load == "add"):
        names = [*table.key, "raw_file"]
        before = read_table(store, table_key("gold", live, table.gold), names)
        after = read_table(store, table_key("gold", new, table.gold), table.key)
        kept = set(zip(*(after[name].to_pylist() for name in table.key), strict=True))
        lost |= {(table.gold, *key) for *key, raw_file in zip(*(before[name].to_pylist() for name in names),
                                                              strict=True)
                 if tuple(key) not in kept and raw_file not in withdrawn_hashes}
    return lost


def lost_problem(lost: set[LostRow]) -> str:
    """How many live rows each table would lose; empty when none."""
    counts = Counter(row[0] for row in lost)
    return "; ".join(f"{count} live row{'s' if count > 1 else ''} of {table} would disappear"
                     for table, count in sorted(counts.items()))


@dataclass(frozen=True)
class Change:
    """One switch to be judged: from ``live`` to ``new``, made from ``files`` with ``rules``."""
    live: Live | None
    new: Live
    files: frozenset[str]
    rules: str


def switch_problem(store: Store, contract: Contract, change: Change) -> str:
    """Why a person must say yes to this version first; empty when it may go live."""
    made = decisions(store)
    accepted = {target for target, decision in made.items() if decision == "accepted"}
    withdrawn = {target for target, decision in made.items() if decision == "withdrawn"}
    if change.live is None or change.new.version in accepted:
        return ""
    limit, new = contract.limits.total_change, change.new
    lost = lost_rows(store, contract, change.live.version, new.version, withdrawn)
    problem = "; ".join(filter(None, [change_problem(change.live, new.rows, Decimal(new.money), limit),
                                      lost_problem(lost)]))
    for version in accepted if problem else ():
        if not _still_counts(store, version, change):
            continue
        rows, money = totals(store, version)            # what the person saw: only the rest is judged
        seen = replace(new, version=version, rows=rows, money=str(money))
        if (not change_problem(seen, new.rows, Decimal(new.money), limit)
                and lost <= lost_rows(store, contract, change.live.version, version, withdrawn)):
            return ""
    return problem


def _still_counts(store: Store, accepted: str, change: Change) -> bool:
    """Does the yes to ``accepted`` also count for the new version?

    Every accepted file is in it, read with the same rules, and what was live when the person said yes
    still is. After that, sales are live which that person never saw.
    """
    made_from = get_json(store, f"{VERSIONS}{accepted}.json")
    said = get_json(store, f"{DECISIONS}{accepted}.json") or {}
    return (made_from is not None and made_from["rules"] == change.rules
            and change.live is not None and said.get("live_then") == change.live.version
            and set(made_from["files"]) <= change.files
            and store.exists(table_key("gold", accepted, "fact_sales")))


def roll_back(store: Store, version: str, at: str, run_id: str) -> Live:
    """Put an earlier version back and take out what made the live one different."""
    seen = read_pointer(store)
    if seen.live is None or version not in seen.live.published:
        raise CannotRollBack(f"{version} was never live")
    if version == seen.live.version:
        return seen.live
    rows, money = totals(store, version)
    take_out_the_cause(store, seen.live.version, version)
    back = Live(version, at, run_id, rows, str(money), seen.live.published)
    if not store.swap(POINTER, json_line(asdict(back)), seen.tag):
        raise RuntimeError("the live version changed at the same moment; look at it and try again")
    return back
