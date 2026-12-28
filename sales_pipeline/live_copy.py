"""The folder Athena reads: ``live/<layer>/<table>/``, a copy of the version the pointer names.

A Glue table has one fixed address. So the tables point at ``live/`` for ever, Terraform owns them
alone, and the function needs no right to change the catalogue. This step copies the live version
there, one table after the other. It reads the pointer again when it is done: if another run moved it
meanwhile, the folder ends at the newest version. Running it twice writes nothing.
"""

from __future__ import annotations

from sales_pipeline.contract import Contract
from sales_pipeline.parquet import FILE, table_key
from sales_pipeline.publish import read_pointer
from sales_pipeline.storage import Store

ROUNDS = 5


def refresh(store: Store, contract: Contract) -> int:
    """Make ``live/`` equal to the live version. Returns how many tables changed."""
    changed = 0
    for _ in range(ROUNDS):
        live = read_pointer(store).live
        if live is None:
            return changed
        changed += _copy(store, contract, live.version)
        after = read_pointer(store).live
        if after is not None and after.version == live.version:
            return changed
    raise RuntimeError("the live version kept changing while its copy was made")


def _copy(store: Store, contract: Contract, version: str) -> int:
    tables = [("gold", name) for name in contract.gold_columns()]
    tables += [("silver", name) for name in contract.silver_columns()]
    changed = 0
    for layer, name in tables:
        data = store.get(table_key(layer, version, name))
        if data is None:
            raise FileNotFoundError(f"{layer}/{version}/{name} is gone")
        copy = f"live/{layer}/{name}/{FILE}"
        if store.get(copy) != data:
            store.put(copy, data, "application/octet-stream")
            changed += 1
    return changed
