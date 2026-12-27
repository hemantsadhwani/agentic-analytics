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
| 6. Refresh | The live version is copied to the folder the Glue tables read | `live_copy.py` |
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

## 7. Record, 28 Dec 2026

**What changed.** Steps 1 to 8 are built. Nothing was deployed and no AWS call was made. Model cost: $0.

**Changed on the way.**
- The first design moved each Glue table's address at every switch. The function then needed a right on the whole
  catalogue, which the boundary's test does not allow. Now the tables have one fixed address, and the last step copies
  the live version there. The function has no Glue right and the boundary is unchanged.
- `tests/test_sales_real_data.py` was asked for by release 4: the real counts, and an empty quarantine.

**Why.** The live site reads one ready-made file. Releases 4 and 6 need tables that are checked and can be traced.

**Proof.**
- `python -m eval.sales_gold_eval`: 27 answered questions, 35 queries, 0 different answers. 0 different cells in 14 tables.
- `python -m eval.chat_eval --fake` pointed at the database made from gold: 34 of 34, 27 of 27 (run once by hand).
- All tests, in six groups: 3,379 passed, 108 skipped, 0 failed. One more was added after: the comparison can fail.
- `terraform test` in `infra/modules/app`: 61 passed, six of them for `sales.tf`. `validate`: dev, prod and bootstrap.

## 8. Not now
- An alarm when a file is late.
- A map from a second system's product codes to ours.
- Building only the new days, and deleting old versions.
- Lake Formation.
