# The sales data pipeline

Sales files go in, and agreed tables come out ([ADR-0047](../docs/adr/0047-sales-data-pipeline.md)). No model is called anywhere here. On in dev since 28 Dec 2026,
off on prod. A good run is also what starts the control tower's look at the newest month (on dev since 29 Dec 2026, not on prod).

Three layers:
- **Raw:** the exact copy of each file.
- **Silver:** clean, typed rows. Bad rows are set aside with their reason, never dropped.
- **Gold:** the agreed tables that everybody reads.

## Start reading here
1. `steps.py`: every step, and `NEXT`, the order they run in.
2. `../specs/sales_tables.yaml`: the contract. Which files, columns, types and limits.
3. `balance.py`: why a wrong run cannot go live.

## The flow
1. **land and plan:** `raw.py` copies the file and notes its hash. Nothing new: the run goes straight to step 6.
2. **silver:** `clean.py` and `silver.py` type the rows; `history.py` looks for values far from the past.
3. **gold:** `gold.py` and `monthly.py` make the tables, with the formulas of `specs/metrics.yaml`.
4. **balance:** `balance.py` counts the rows and adds the money again, from the stored files. Not equal: stop.
5. **publish:** `publish.py` compares with the live version, then moves one pointer.
6. **load and refresh:** `warehouse_load.py` brings the warehouse to the live version, if there is one. `live_copy.py` renews the copy for queries.

A deploy may add a function that reads the warehouse. The deploy itself then sends the step `grant`, which lets that function sign in. No run has this step.

## The files
| File | What it is |
|---|---|
| `steps.py`, `run.py`, `handler.py` | The steps, one whole run on a folder, and the Lambda function |
| `contract.py`, `contract_page.py` | Reads the contract, and writes it as [a page for people](../docs/data/sales_tables.md) |
| `raw.py`, `clean.py`, `silver.py`, `gold.py`, `monthly.py` | The layers |
| `history.py`, `balance.py` | The checks |
| `publish.py`, `rollback.py`, `live_copy.py` | Going live, going back, and the copy for queries |
| `warehouse_load.py`, `names_file.py` | Loading the published version into the warehouse, and the file with names only ([ADR-0050](../docs/adr/0050-sales-numbers-in-aurora-dsql.md)) |
| `decisions.py` | What a person decided about rows that wait |
| `lineage.py` | From a gold number back to the raw row |
| `today_db.py` | The old one-file database, built from gold, to compare |
| `storage.py`, `parquet.py` | Where files are kept, and rows as files |
| `__main__.py` | The command: `python -m sales_pipeline --help` |

How to run it on AWS: [the runbook](../docs/runbooks/sales_pipeline.md). Proof: `python -m eval.sales_gold_eval`.
