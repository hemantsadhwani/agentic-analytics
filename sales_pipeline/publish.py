"""Going live: compare the new version with the live one, then move one pointer.

``gold/live.json`` names the live version. It is the only switch: every reader that needs all tables
of one moment reads it first. It is replaced only if nobody else replaced it since this run began,
so two runs at once can never undo each other. Old versions stay, so going back is one move too.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from decimal import Decimal

from sales_pipeline.parquet import read_table, table_key
from sales_pipeline.storage import Store, json_line

POINTER = "gold/live.json"


@dataclass(frozen=True)
class Live:
    """What is live now. ``published`` lists every version that ever was; ``taken_back`` stays off."""
    version: str
    published_at: str
    run_id: str
    rows: int
    money: str
    published: tuple[str, ...] = ()
    taken_back: tuple[str, ...] = ()


@dataclass(frozen=True)
class Pointer:
    """The live version as it was read, with the tag that proves it has not changed since."""
    live: Live | None
    tag: str


class CannotRollBack(ValueError):
    """The version was never live, so nobody checked it."""


def read_pointer(store: Store) -> Pointer:
    data, tag = store.read_tagged(POINTER)
    if data is None:
        return Pointer(None, tag)
    record = json.loads(data)
    lists = {name: tuple(record[name]) for name in ("published", "taken_back")}
    return Pointer(Live(**{**record, **lists}), tag)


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
        new = replace(new, published=seen.live.published, taken_back=seen.live.taken_back)
    new = replace(new, published=tuple(dict.fromkeys([*new.published, new.version])))
    return store.swap(POINTER, json_line(asdict(new)), seen.tag)


def roll_back(store: Store, version: str, at: str, run_id: str) -> Live:
    """Put an earlier version back. The one taken off is remembered, so no run publishes it again."""
    seen = read_pointer(store)
    if seen.live is None or version not in seen.live.published:
        raise CannotRollBack(f"{version} was never live")
    if version == seen.live.version:
        return seen.live
    rows, money = totals(store, version)
    off = [v for v in dict.fromkeys([*seen.live.taken_back, seen.live.version]) if v != version]
    back = Live(version, at, run_id, rows, str(money), seen.live.published, tuple(off))
    if not store.swap(POINTER, json_line(asdict(back)), seen.tag):
        raise RuntimeError("the live version changed at the same moment; look at it and try again")
    return back
