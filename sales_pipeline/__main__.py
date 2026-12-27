"""The pipeline on a folder, for a laptop and the tests. Nothing here talks to AWS unless --store is s3://.

    python -m sales_pipeline copy-sample --store .sales      # put the pinned files into incoming/
    python -m sales_pipeline run --store .sales
    python -m sales_pipeline quarantine --store .sales [--version v...]
    python -m sales_pipeline trace --store .sales --order SO43697 --line 1
    python -m sales_pipeline contract --write                # docs/data/sales_tables.md
"""

from __future__ import annotations

import argparse
import sys

from sales_pipeline.contract import load_contract
from sales_pipeline.contract_page import PAGE, render
from sales_pipeline.lineage import rows_behind
from sales_pipeline.parquet import read_rows, table_key
from sales_pipeline.publish import read_pointer
from sales_pipeline.run import ended_well, run
from sales_pipeline.steps import Settings
from sales_pipeline.storage import Store, open_store
from samples.load_adventureworks import SCHEMA, fetch


def copy_sample(store: Store) -> None:
    """Act as the approved sender: put each pinned file where the pipeline looks."""
    for table in SCHEMA:
        store.put(f"incoming/adventureworks/{table}.csv", fetch(f"{table}.csv", offline=False).read_bytes(),
                  "text/csv")


def _live_version(store: Store) -> str:
    live = read_pointer(store).live
    if live is None:
        raise SystemExit("no version is live yet: run the pipeline first")
    return live.version


def _trace(store: Store, order: str, line: int) -> None:
    wanted = {"order_number": order, "order_line": line}
    for origin in rows_behind(store, load_contract(), _live_version(store), wanted):
        print(f"{origin.row['sales_amount']} USD <- {origin.raw_file.raw_key}, row {origin.raw_row}")
        print(f"  {origin.raw_line}")


def _quarantine(store: Store, version: str | None) -> None:
    rows = read_rows(store, table_key("silver", version or _live_version(store), "sales_quarantine"))
    for row in rows:
        print(f"{row['source_table']} row {row['raw_row']}: {row['reason']}: {row['detail']}")
    print(f"{len(rows)} rows wait in quarantine")


def _contract(write: bool) -> None:
    page = render(load_contract())
    if write:
        PAGE.write_text(page, encoding="utf-8", newline="\n")
        print(f"wrote {PAGE}")
    else:
        print(page)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m sales_pipeline")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("copy-sample", "run", "quarantine", "trace"):
        commands.add_parser(name).add_argument("--store", default=".sales", help="a folder or s3://bucket")
    commands.choices["quarantine"].add_argument("--version")
    commands.choices["trace"].add_argument("--order", required=True)
    commands.choices["trace"].add_argument("--line", type=int, default=1)
    commands.add_parser("contract").add_argument("--write", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = _arguments()
    if args.command == "contract":
        _contract(args.write)
        return 0
    store = open_store(args.store)
    if args.command == "copy-sample":
        copy_sample(store)
    elif args.command == "quarantine":
        _quarantine(store, args.version)
    elif args.command == "trace":
        _trace(store, args.order, args.line)
    else:
        return 0 if ended_well(run(Settings(store, load_contract()))) else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
