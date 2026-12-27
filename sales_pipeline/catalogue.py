"""The Glue Data Catalog follows the pointer: each table's address becomes the live version's folder.

Terraform makes the databases and the tables, with the contract's columns. This step changes one
thing in them, the address. It reads the pointer again when it is done, so if another run moved it
meanwhile, the tables end at the newest version. Running it twice changes nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sales_pipeline.contract import Contract, databases
from sales_pipeline.publish import read_pointer
from sales_pipeline.storage import Store

# What Glue's UpdateTable accepts; GetTable returns more (dates, ids), which it refuses.
_INPUT_FIELDS = ("Name", "Description", "Owner", "Retention", "StorageDescriptor", "PartitionKeys",
                 "TableType", "Parameters")
ROUNDS = 5


@dataclass(frozen=True)
class Catalogue:
    """The Glue databases of one environment."""
    glue: Any                   # a boto3 Glue client
    environment: str            # aref-dev
    bucket_url: str             # s3://<bucket>

    def follow(self, store: Store, contract: Contract) -> int:
        """Point every gold and silver table at the live version. Returns how many moved."""
        moved = 0
        for _ in range(ROUNDS):
            live = read_pointer(store).live
            if live is None:
                return moved
            moved += self._point_at(contract, live.version)
            after = read_pointer(store).live
            if after is not None and after.version == live.version:
                return moved
        raise RuntimeError("the live version kept changing while the catalogue followed it")

    def _point_at(self, contract: Contract, version: str) -> int:
        tables = [("gold", name) for name in contract.gold_columns()]
        tables += [("silver", name) for name in contract.silver_columns()]
        base = databases(self.environment)
        return sum(self._move(base[layer], name, f"{self.bucket_url}/{layer}/{version}/{name}/")
                   for layer, name in tables)

    def _move(self, database: str, table: str, address: str) -> bool:
        found = self.glue.get_table(DatabaseName=database, Name=table)["Table"]
        if found["StorageDescriptor"].get("Location") == address:
            return False
        change = {name: found[name] for name in _INPUT_FIELDS if name in found}
        change["StorageDescriptor"] = {**found["StorageDescriptor"], "Location": address}
        self.glue.update_table(DatabaseName=database, TableInput=change, SkipArchive=True)
        return True
