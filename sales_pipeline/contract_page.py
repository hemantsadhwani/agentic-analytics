"""The contract as a page for people: ``docs/data/sales_tables.md``, made from the YAML file.

A test compares the page with the contract, so the page cannot fall behind.
"""

from __future__ import annotations

from sales_pipeline.contract import ROOT, Column, Contract

PAGE = ROOT / "docs" / "data" / "sales_tables.md"

INTRO = """\
# The sales tables: names, columns and places

Made from `specs/sales_tables.yaml` by `python -m sales_pipeline contract --write`. Do not edit by hand.
The decision is [ADR-0047](../adr/0047-sales-data-pipeline.md).
On dev since 28 Dec 2026, live on prod since 29 Dec 2026.

**In one line:** this is what releases 4 (Aurora DSQL) and 6 (AWS Context) may rely on.

## Databases in the Glue catalogue

| Layer | dev | prod |
|---|---|---|
| gold, the agreed tables | `aref_dev_sales_gold` | `aref_prod_sales_gold` |
| silver, clean rows and quarantine | `aref_dev_sales_silver` | `aref_prod_sales_silver` |
| ops, run and file records | `aref_dev_sales_ops` | `aref_prod_sales_ops` |

Athena workgroup: `aref-dev-sales` and `aref-prod-sales`. One query may read at most 100 MB.

## Places in S3

One private bucket for each environment: `aref-<env>-sales-<account>`.

| Key | What it holds | Format |
|---|---|---|
| `incoming/<source>/.../<Table>.csv` | Where an approved sender puts a file | as sent |
| `raw/<source>/<Table>/<sha256>/<Table>.csv` | The exact copy, never edited | as sent |
| `silver/<version>/<table>/data.parquet` | Clean rows, quarantine, repeats | Parquet, snappy |
| `gold/<version>/<table>/data.parquet` | The agreed tables | Parquet, snappy |
| `gold/live.json` | The one pointer: `{"version": ...}`. It names the live version | JSON |
| `live/<layer>/<table>/data.parquet` | The live version again, for the Glue tables | Parquet, snappy |
| `ops/raw_files/`, `ops/run_balance/` | One JSON line for each file, one for each run | JSON lines |
| `ops/decisions/` | What a person decided about a file or a version, when, and every decision before | JSON |
| `ops/versions/` | What each version was made from: files, decisions, rules | JSON |
| `ops/arrivals/`, `ops/refused_files/` | Full-table files already taken in; files the door refused | JSON |
| `athena-results/` | Query results, deleted after 7 days | CSV |

- **No partitions.** The largest table is about 3 MB; many small files would make it slower.
- **A version** is a short code made from the raw files, the decisions and the rules.
  Same input, same version.
- **To read all tables of one version:** read `gold/live.json` first, then only that version's folder.
- **`live/` is copied after the switch**, one table after the other. A query that joins two tables in
  those seconds can see two versions, or fail once and work on the next try. A loader uses the pointer.

## For release 4: the same answers as today's database

Today's database stores money as floating-point numbers and dates as text. These tables do not.

- **Money.** A view that must give today's answers casts it: `CAST(sales_amount AS double precision)`.
  The golden questions were compared that way, in SQLite: gold's money went into floating-point columns.
- **Without the cast** the sums are exact, and a rounded total can differ by one cent from today's. It
  happens when the true sum ends in exactly half a cent: 33 sales and 30 margin values of `monthly_sales`.
- **Dates.** Today they are text, `YYYY-MM-DD`. A view gives `to_char(order_date, 'YYYY-MM-DD')`.
- **An empty part of a key.** `subcategory_key` belongs to the key of `monthly_sales` and can be empty,
  because a product may have no subcategory. A primary key does not allow that: use a unique index, or a
  value such as 0 for "none".
"""


def _rows(columns: list[Column]) -> list[str]:
    lines = ["| Column | Type | Name in today's database | Note |", "|---|---|---|---|"]
    for c in columns:
        notes = [c.about] if c.about else []
        if c.optional:
            notes.append("can be empty")
        if c.metric:
            notes.append(f"governed metric `{c.metric}`")
        today = f"`{c.source}`" if c.source else ""
        lines.append(f"| `{c.name}` | `{c.type}` | {today} | {'; '.join(notes)} |")
    return lines


def _section(name: str, about: str, columns: list[Column], extra: str = "") -> list[str]:
    return ["", f"### `{name}`", "", about + extra, "", *_rows(columns)]


def render(contract: Contract) -> str:
    """The whole page as Markdown."""
    lines = [INTRO.rstrip(), "", "## Gold tables", "",
             "`raw_file` and `raw_row` are in every table except `monthly_sales`."]
    for table in contract.tables:
        lines += _section(table.gold, table.about, [*table.columns, *contract.lineage],
                          f" Key: {', '.join(f'`{k}`' for k in table.key)}.")
    monthly = contract.monthly_sales
    lines += _section(monthly.gold, monthly.about, monthly.columns,
                      f" Key: {', '.join(f'`{k}`' for k in monthly.key)}.")
    lines += ["", "## Silver tables", "",
              "Same columns as the gold table beside it.", "",
              "| Silver | Gold | From the files |", "|---|---|---|"]
    lines += [f"| `{t.silver}` | `{t.gold}` | {', '.join(t.files)} |" for t in contract.tables]
    for name, side in contract.side_tables.items():
        lines += _section(name, side.about, side.columns)
    lines += ["", "## Ops tables"]
    for name, side in contract.ops_tables.items():
        lines += _section(name, side.about, side.columns)
    return "\n".join(lines) + "\n"
