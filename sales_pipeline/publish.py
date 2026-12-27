"""Going live: compare the new version with the live one, then move one pointer.

``gold/live.json`` names the live version. It is the only switch: every reader that needs all tables
of one moment reads it first. It is replaced only if nobody else replaced it since this run began,
so two runs at once can never undo each other. Old versions stay, so going back is one move too: see
``roll_back``, and ``rollback.py`` for how the bad data is kept out.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from decimal import Decimal

from sales_pipeline.contract import Contract
from sales_pipeline.parquet import read_table, table_key
from sales_pipeline.rollback import CannotRollBack, take_out_the_cause
from sales_pipeline.storage import Store, json_line

__all__ = ["CannotRollBack", "Live", "Pointer", "change_problem", "lost_rows", "read_pointer", "roll_back",
           "switch", "totals"]
POINTER = "gold/live.json"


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


def lost_rows(store: Store, contract: Contract, live: Live | None, version: str,
              withdrawn: set[str]) -> str:
    """Rows of the live version that the new one no longer has; empty when none is lost.

    Only tables that grow (``load: add``) are asked. A row of a file a person withdrew is not lost: it
    was taken out on purpose.
    """
    if live is None:
        return ""
    withdrawn_hashes = {file_id.rsplit("-", 1)[-1] for file_id in withdrawn}
    problems = []
    for table in (t for t in contract.tables if t.load == "add"):
        names = [*table.key, "raw_file"]
        old = read_table(store, table_key("gold", live.version, table.gold), names)
        new = read_table(store, table_key("gold", version, table.gold), table.key)
        kept = set(zip(*(new[name].to_pylist() for name in table.key), strict=True))
        lost = sum(1 for *key, raw_file in zip(*(old[name].to_pylist() for name in names), strict=True)
                   if tuple(key) not in kept and raw_file not in withdrawn_hashes)
        if lost:
            problems.append(f"{lost} live row{'s' if lost > 1 else ''} of {table.gold} would disappear")
    return "; ".join(problems)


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
