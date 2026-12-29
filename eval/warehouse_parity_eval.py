"""Does the warehouse give the same answers as today's file? Every SELECT we have ever stored, on both.

    SALES_WAREHOUSE_URL=postgresql://... python -m eval.warehouse_parity_eval    # loads a test database
    SALES_WAREHOUSE_URL=dsql://aref_reader@... python -m eval.warehouse_parity_eval --names sales_names.sqlite

With ``--names`` it only reads: the version that the names file of the live system belongs to, as the reader.
No model runs. The statements are the golden queries and the SQL that models wrote in past runs
(``eval/datasets``, ``eval/results``). Each runs on today's SQLite file and, through the product's own
``run_query``, on the warehouse. Money may differ by one cent: an exact half cent has no right side. Each
such statement is printed, so a person can see that it is money.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from typing import Any

from agentic_reporting.data.query import QueryResult, is_number, run_query
from eval.sales_gold_eval import gold_run
from sales_pipeline.contract import load_contract
from sales_pipeline.storage import FolderStore
from sales_pipeline.warehouse_load import NAMES_KEY, Warehouse, load_live
from samples.load_adventureworks import DEFAULT_DB

ROOT = Path(__file__).resolve().parent
_SELECT = re.compile(r"\s*(select|with)\b.*\bfrom\b.*\b(Fact|Dim)", re.IGNORECASE | re.DOTALL)
ONE_CENT = 0.0101
ROWS = 5_000
EXAMPLES = 40


def stored_queries(folder: Path = ROOT) -> dict[str, str]:
    """SQL text -> the file it was found in."""
    found: dict[str, str] = {}
    for path in sorted(folder.glob("**/*.json")):
        _collect(json.loads(path.read_text(encoding="utf-8")), path.name, found)
    return found


def _collect(value: Any, source: str, found: dict[str, str]) -> None:
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            _collect(item, source, found)
    elif isinstance(value, str) and _SELECT.match(value):
        found.setdefault(value.strip(), source)


def compare(names_file: Path, sql: str) -> tuple[str, str]:
    """(verdict, detail) for one statement."""
    try:
        today = run_query(DEFAULT_DB, sql, row_cap=ROWS)
    except (ValueError, sqlite3.Error):
        return "refused today too", ""
    try:
        new = run_query(names_file, sql, row_cap=ROWS)
    except (ValueError, sqlite3.Error) as error:
        return "refused only by the warehouse", str(error)[:160]
    if today.columns != new.columns:
        return "DIFFERENT", f"columns {today.columns} and {new.columns}"
    return _compare_rows(today, new)


def _compare_rows(today: QueryResult, new: QueryResult) -> tuple[str, str]:
    if len(today.rows) != len(new.rows):
        return "DIFFERENT", f"{len(today.rows)} rows and {len(new.rows)}"
    for limit, verdict in ((1e-6, "same"), (ONE_CENT, "same but for a half cent")):
        if _all_close(today.rows, new.rows, limit):
            return verdict, ""
        if _all_close(sorted(today.rows, key=_order), sorted(new.rows, key=_order), limit):
            return f"{verdict}, rows in another order", ""
    pairs = zip(today.rows, new.rows, strict=True)
    return "DIFFERENT", next(f"{a} and {b}" for a, b in pairs if a != b)[:160]


def _order(row: list[Any]) -> list[tuple[str, str]]:
    return [(type(cell).__name__, f"{cell:.1f}" if is_number(cell) else str(cell)) for cell in row]


def _all_close(left: list[list[Any]], right: list[list[Any]], limit: float) -> bool:
    return all(_close(a, b, limit) for one, other in zip(left, right, strict=True)
               for a, b in zip(one, other, strict=True))


def _close(a: Any, b: Any, limit: float) -> bool:
    if is_number(a) and is_number(b):
        return abs(a - b) <= max(limit, 1e-9 * abs(a))
    return a == b


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--names", type=Path, help="the live system's names file; "
                        "without it, a test database is loaded")
    chosen = parser.parse_args().names
    with tempfile.TemporaryDirectory() as folder:
        names_file = chosen or _load_a_test_database(os.environ["SALES_WAREHOUSE_URL"], Path(folder))
        queries = stored_queries()
        started = time.monotonic()
        with ThreadPoolExecutor(6) as workers:
            verdicts = list(workers.map(partial(compare, names_file), queries))
    print(f"{len(queries)} stored statements in {time.monotonic() - started:.1f} s")
    for verdict, count in Counter(verdict for verdict, _ in verdicts).most_common():
        print(f"{count:5} {verdict}")
    odd = [(sql, *found) for sql, found in zip(queries, verdicts, strict=True)
           if found[0].startswith(("DIFFERENT", "refused only", "same but"))]
    odd.sort(key=lambda one: one[1] != "DIFFERENT")
    for sql, verdict, detail in odd[:EXAMPLES]:
        print(f"\n{verdict} [{queries[sql]}]: {detail}\n  {' '.join(sql.split())[:300]}")
    return 1 if any(verdict == "DIFFERENT" for verdict, _ in verdicts) else 0


def _load_a_test_database(url: str, folder: Path) -> Path:
    if url.startswith("dsql://"):
        raise SystemExit("give --names for the live system: this check never writes there")
    store, _ = gold_run(folder / "store")
    started = time.monotonic()
    schema = load_live(store, load_contract(), Warehouse(url))
    print(f"loaded {schema} in {time.monotonic() - started:.1f} s")
    return _names_file(store, folder)


def _names_file(store: FolderStore, folder: Path) -> Path:
    path = folder / "sales_names.sqlite"
    path.write_bytes(store.get(NAMES_KEY) or b"")
    return path


if __name__ == "__main__":
    sys.exit(main())
