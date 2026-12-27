# Plan: the sales data pipeline (raw, silver, gold)

**Status:** release 3 of the build plan, approved by the owner on 27 Dec 2026. Built on branch `r3-sales-pipeline`.
**Size:** risky (data, infrastructure). Decision page: [ADR-0047](../adr/0047-sales-data-pipeline.md).

## 1. Goal
The sales data goes through raw, silver and gold on S3, and every number can be traced to its file and row.
The live site does not change: it reads its SQLite file until release 4.

## 2. Changes, in order

| Step | Change | Files |
|---|---|---|
| 1. Contract | Tables, columns, types, places. Releases 4 and 6 build on it | `specs/sales_tables.yaml`, `docs/data/sales_tables.md` |
| 2. Raw | Approved source, hash, exact copy, no file twice | `sales_pipeline/storage.py`, `raw.py` |
| 3. Silver | Types, one id, repeats, quarantine, checks against history, the limit | `clean.py`, `history.py`, `silver.py` |
| 4. Gold | The agreed tables, and month totals from the governed formulas | `gold.py`, `monthly.py` |
| 5. Balance and switch | Recount from the stored files, compare, one pointer, roll back | `balance.py`, `publish.py` |
| 6. Catalogue | The Glue tables follow the pointer | `catalogue.py` |
| 7. Runner | The same steps on a folder and in one Lambda | `steps.py`, `run.py`, `handler.py` |
| 8. AWS | Bucket, catalogue, workgroup, state machine, schedule, roles, alarm. Off by default | `infra/modules/app/sales.tf`, `infra/bootstrap/` |

## 3. Reuse
- The pinned files and their column order: `samples/load_adventureworks.py`.
- Files in a folder or in S3: `agentic_reporting/blobs.py`.
- The governed formulas: `schema_graph.load_metrics` and `specs/metrics.yaml`.
- The image, the state machine shape and the alarm: as `infra/modules/app/ingest.tf`.

## 4. Proof
- The answered questions of `eval/datasets/golden/chat_questions_adventureworks.json`, run as written on a
  database built from gold, give the same values as today's database.
- Tests for each promise: a bad row, a repeated file, a repeated row, an odd price, a file above the limit,
  a run killed between silver and gold, two runs at once, an unbalanced run.
- `terraform test` in `infra/modules/app`: off by default, nothing changes; on, only what is needed.

## 5. Out of scope
- The live site, Aurora DSQL (release 4) and AWS Context (release 6).
- Any call to AWS. Nothing is created tonight.
- Lake Formation. The decision page says what it would add.

## 6. Rollback
The switch is `sales_pipeline_enabled = false`. The product does not read these tables, so nothing else moves.
A bad version is taken back with one step: `rollback`.
