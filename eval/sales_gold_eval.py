"""Does gold give the same answers as today's database? Offline, no model, no AWS.

    python -m eval.sales_gold_eval                      # needs samples/.cache/adventureworks
    python -m eval.sales_gold_eval --out eval/results/sales_gold_same_answers.json

1. The pipeline runs from the pinned files to gold, in a temporary folder.
2. Today's tables are built again from gold, as a SQLite file (``sales_pipeline/today_db.py``).
3. Every cell of all 14 tables is compared with ``samples/adventureworks.sqlite``.
4. The answered questions of the chat's golden set run on both files with their own reference SQL,
   as written, through the product's read-only query function. The results are compared exactly.
5. ``monthly_sales`` is compared with the governed formulas run on today's database.

A difference is listed, never hidden. The exit code is 1 for any difference: an answer, a cell, the
number of rows, a column, a month group, or a row that waits in quarantine. One is allowed and still
printed: a month total one cent away, because today's floating-point sums cannot hold half a cent.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any

from agentic_reporting.data.query import run_query
from agentic_reporting.data.schema_graph import load_metrics
from sales_pipeline.__main__ import copy_sample
from sales_pipeline.contract import Contract, load_contract
from sales_pipeline.parquet import read_rows, table_key
from sales_pipeline.run import run
from sales_pipeline.steps import Settings, State
from sales_pipeline.storage import FolderStore, Store
from sales_pipeline.today_db import build_today_db
from samples.load_adventureworks import DEFAULT_DB, SCHEMA

GOLDEN = Path(__file__).resolve().parent / "datasets" / "golden" / "chat_questions_adventureworks.json"
SQL_FIELDS = ("reference_sql", "reference_sql_earlier")
MOST_SHOWN = 5
ONE_CENT = Decimal("0.01")


def gold_run(folder: Path) -> tuple[Store, State]:
    """The pinned files, through every step, into gold."""
    store = FolderStore(folder)
    copy_sample(store)
    return store, run(Settings(store, load_contract()))


def _cells(db: Path, table: str) -> tuple[list[str], list[tuple[Any, ...]]]:
    con = sqlite3.connect(db)
    try:
        cursor = con.execute(f'SELECT * FROM "{table}" ORDER BY rowid')
        return [c[0] for c in cursor.description], cursor.fetchall()
    finally:
        con.close()


def compare_table(today: Path, gold: Path, table: str) -> dict[str, Any]:
    """Rows, cells that differ, and the largest difference between two numbers."""
    names, left = _cells(today, table)
    gold_names, right = _cells(gold, table)
    different, largest = {}, 0.0
    for old_row, new_row in zip(left, right, strict=False):
        for name, old, new in zip(names, old_row, new_row, strict=True):
            if old == new:
                continue
            different[name] = different.get(name, 0) + 1
            both_numbers = isinstance(old, int | float) and isinstance(new, int | float)
            largest = max(largest, abs(old - new) if both_numbers else float("inf"))
    return {"table": table, "rows_today": len(left), "rows_gold": len(right),
            "same_columns": names == gold_names, "cells": len(left) * len(names),
            "different_cells": different, "largest_difference": largest}


def compare_answers(today: Path, gold: Path) -> dict[str, Any]:
    """Every answered golden question, on both databases, value by value."""
    questions = json.loads(GOLDEN.read_text(encoding="utf-8"))["questions"]
    answered = [q for q in questions if q["expected_status"] == "answered"]
    queries, differences = 0, []
    for question in answered:
        for field in (f for f in SQL_FIELDS if f in question):
            queries += 1
            old, new = (run_query(db, question[field]).rows for db in (today, gold))
            if list(map(tuple, old)) != list(map(tuple, new)):
                differences.append({"question": question["question"], "sql": field,
                                    "today": old, "gold": new})
    return {"golden_file": GOLDEN.name, "questions_in_file": len(questions),
            "answered_questions": len(answered), "queries_run": queries, "different_answers": differences}


def compare_monthly(today: Path, store: Store, contract: Contract, version: str) -> dict[str, Any]:
    """``monthly_sales`` beside the same governed formulas on today's floating-point numbers."""
    columns = [c for c in contract.monthly_sales.columns if c.metric]
    metrics = {m.name: m.expression for m in load_metrics()}
    formulas = ", ".join(metrics[c.metric or ""] for c in columns)
    sql = (f'SELECT substr(FactSales.OrderDate, 1, 7), FactSales.Channel, FactSales.SalesTerritoryKey, '
           f'p.ProductSubcategoryKey, {formulas} FROM FactSales JOIN DimProduct p '
           f'ON FactSales.ProductKey = p.ProductKey GROUP BY 1, 2, 3, 4')
    con = sqlite3.connect(today)
    try:
        old = {tuple(r[:4]): r[4:] for r in con.execute(sql)}
    finally:
        con.close()
    key = contract.monthly_sales.key
    new = {tuple(r[k] for k in key): r for r in read_rows(store, table_key("gold", version, "monthly_sales"))}
    different: dict[str, int] = {}
    largest: dict[str, Decimal] = {}
    for group in sorted(old.keys() & new.keys(), key=str):
        for value, column in zip(old[group], columns, strict=True):
            gap = abs(Decimal(repr(value)) - Decimal(new[group][column.name]))
            if gap:
                different[column.name] = different.get(column.name, 0) + 1
                largest[column.name] = max(largest.get(column.name, Decimal(0)), gap)
    return {"groups_today": len(old), "groups_gold": len(new), "same_groups": old.keys() == new.keys(),
            "different_values": different, "largest_difference": {k: str(v) for k, v in largest.items()}}


def evaluate(today: Path, work: Path) -> dict[str, Any]:
    """The whole comparison, as one record."""
    contract = load_contract()
    store, state = gold_run(work / "store")
    if state["status"] != "refreshed":
        raise SystemExit(f"the pipeline did not publish: {state}")
    gold = build_today_db(store, contract, state["version"], work / "from_gold.sqlite")
    return {"answers": compare_answers(today, gold),
            "tables": [compare_table(today, gold, table) for table in SCHEMA],
            "monthly_sales": compare_monthly(today, store, contract, state["version"]),
            "quarantined": state["quarantined"], "repeats": state["repeats"]}


def _table_problems(table: dict[str, Any]) -> list[str]:
    found = []
    if table["rows_today"] != table["rows_gold"]:
        found.append(f"{table['table']}: {table['rows_today']} rows today, {table['rows_gold']} in gold")
    if not table["same_columns"]:
        found.append(f"{table['table']}: other columns")
    if table["different_cells"]:
        found.append(f"{table['table']}: different cells {table['different_cells']}")
    return found


def problems(report: dict[str, Any]) -> list[str]:
    """Every difference that makes the comparison fail."""
    found = [f"different answer: {d['question']}" for d in report["answers"]["different_answers"]]
    for table in report["tables"]:
        found += _table_problems(table)
    monthly = report["monthly_sales"]
    if not monthly["same_groups"]:
        found.append("monthly_sales: other groups than today")
    if too_far := {k: v for k, v in monthly["largest_difference"].items() if Decimal(v) > ONE_CENT}:
        found.append(f"monthly_sales: more than one cent away {too_far}")
    if report["quarantined"] or report["repeats"]:
        found.append(f"{report['quarantined']} rows in quarantine, {report['repeats']} repeats")
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        report = evaluate(args.db, Path(work))
    answers = report["answers"]
    print(f"{answers['answered_questions']} answered questions, {answers['queries_run']} queries, "
          f"{len(answers['different_answers'])} different answers")
    for table in (t for t in report["tables"] if t["different_cells"]):
        print(f"{table['table']}: {table['different_cells']}, "
              f"largest difference {table['largest_difference']}")
    print(f"monthly_sales: {report['monthly_sales']}")
    if args.out:
        args.out.write_text(json.dumps(report, indent=1, default=str) + "\n", encoding="utf-8", newline="\n")
    for difference in answers["different_answers"][:MOST_SHOWN]:
        print(difference)
    found = problems(report)
    print("no difference that counts" if not found else "\n".join(found))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
