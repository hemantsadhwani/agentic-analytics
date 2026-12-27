"""The contract of the sales pipeline: files, columns, types, limits (``specs/sales_tables.yaml``).

    contract = load_contract()
    contract.gold_columns()["fact_sales"]        # the Glue columns of a gold table, in order

The same file gives Terraform the Glue tables, so the catalogue and the Parquet files cannot differ.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

ROOT = Path(__file__).resolve().parent.parent
CONTRACT_FILE = ROOT / "specs" / "sales_tables.yaml"
FACT = "sales"                  # silver name of the one table that holds money
MONTHLY = "monthly_sales"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Column(_Strict):
    name: str
    type: str
    source: str | None = None
    metric: str | None = None
    optional: bool = False
    about: str = ""


class SourceFile(_Strict):
    """``set``: values the file does not have. ``required``: optional columns this file must fill."""
    set: dict[str, str] = Field(default_factory=dict)
    required: list[str] = Field(default_factory=list)


class Parent(_Strict):
    """Rows of ``table`` that a row must belong to: the same ``columns``, among the rows with ``where``."""
    table: str
    columns: list[str]
    where: dict[str, str] = Field(default_factory=dict)


class Table(_Strict):
    silver: str
    gold: str
    files: dict[str, SourceFile]
    load: Literal["whole", "add"]
    key: list[str]
    refs: dict[str, str] = Field(default_factory=dict)
    belongs_to: Parent | None = None
    about: str
    columns: list[Column]


class Monthly(_Strict):
    gold: str
    about: str
    key: list[str]
    columns: list[Column]


class SideTable(_Strict):
    about: str
    columns: list[Column]


class Source(_Strict):
    pinned: bool
    about: str


class Limits(_Strict):
    max_file_mb: int
    bad_row_share: float
    price_times: int
    market_day_times: int
    market_history_days: int
    total_change: float
    extra_fields: int


class Contract(_Strict):
    sources: dict[str, Source]
    limits: Limits
    lineage: list[Column]
    tables: list[Table]
    monthly_sales: Monthly
    side_tables: dict[str, SideTable]
    ops_tables: dict[str, SideTable]

    @model_validator(mode="after")
    def _names_agree(self) -> Contract:
        """A reference may only point at a table listed before it, so parents are cleaned first."""
        seen: set[str] = set()
        for table in self.tables:
            named = {*table.key, *table.refs, *(table.belongs_to.columns if table.belongs_to else [])}
            for file in table.files.values():
                named |= {*file.set, *file.required}
            if unknown := named - {c.name for c in table.columns}:
                raise ValueError(f"{table.silver}: no such column {sorted(unknown)}")
            parents = {*table.refs.values(), *([table.belongs_to.table] if table.belongs_to else [])}
            if late := parents - seen:
                raise ValueError(f"{table.silver}: refers to {sorted(late)}, which must come before it")
            seen.add(table.silver)
        return self

    def table_of_file(self, source_table: str) -> Table | None:
        """The table a source file feeds, or None when the contract does not know the file."""
        return next((t for t in self.tables if source_table in t.files), None)

    def gold_columns(self) -> dict[str, list[Column]]:
        """Every gold table's columns, in file order."""
        out = {t.gold: [*t.columns, *self.lineage] for t in self.tables}
        return {**out, self.monthly_sales.gold: self.monthly_sales.columns}

    def silver_columns(self) -> dict[str, list[Column]]:
        """Every silver table's columns, the quarantine and the repeats included."""
        out = {t.silver: [*t.columns, *self.lineage] for t in self.tables}
        return {**out, **{name: side.columns for name, side in self.side_tables.items()}}


@lru_cache(maxsize=4)
def load_contract(path: Path = CONTRACT_FILE) -> Contract:
    """The contract, read and checked once per process."""
    raw: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return Contract.model_validate(raw)


def databases(name: str) -> dict[str, str]:
    """Glue database names of one environment: ``aref-dev`` -> ``aref_dev_sales_gold`` and so on."""
    base = name.replace("-", "_")
    return {layer: f"{base}_sales_{layer}" for layer in ("gold", "silver", "ops")}
