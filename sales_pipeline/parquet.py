"""Rows to a Parquet file and back, in the contract's types. The same rows always give the same bytes."""

from __future__ import annotations

import io
import re
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from sales_pipeline.clean import Row
from sales_pipeline.contract import Column
from sales_pipeline.storage import Store

FILE = "data.parquet"
# A reader skips the blocks whose dates it does not need, so the sales table is cut into blocks.
ROWS_PER_BLOCK = 20_000
_SIMPLE = {"string": pa.string(), "bigint": pa.int64(), "date": pa.date32()}


def table_key(layer: str, version: str, table: str) -> str:
    return f"{layer}/{version}/{table}/{FILE}"


def arrow_type(glue_type: str) -> pa.DataType:
    if glue_type in _SIMPLE:
        return _SIMPLE[glue_type]
    parts = re.fullmatch(r"decimal\((\d+),(\d+)\)", glue_type)
    if parts is None:
        raise TypeError(f"no Parquet type for {glue_type}")
    return pa.decimal128(int(parts[1]), int(parts[2]))


def write_rows(store: Store, key: str, columns: list[Column], rows: list[Row]) -> None:
    arrays = {c.name: pa.array([row[c.name] for row in rows], arrow_type(c.type)) for c in columns}
    out = io.BytesIO()
    pq.write_table(pa.table(arrays), out, row_group_size=ROWS_PER_BLOCK)
    store.put(key, out.getvalue(), "application/octet-stream")


def read_table(store: Store, key: str, columns: list[str] | None = None) -> pa.Table:
    data = store.get(key)
    if data is None:
        raise FileNotFoundError(f"{key} does not exist")
    return pq.read_table(io.BytesIO(data), columns=columns)


def read_rows(store: Store, key: str, columns: list[str] | None = None) -> list[dict[str, Any]]:
    return read_table(store, key, columns).to_pylist()
