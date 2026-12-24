# Plan: the document search on Amazon S3 Vectors

**Size:** risky (production data path, permissions, both workflows)
**Date:** 2026-12-23
**Status:** approved by the owner on 23 Dec 2026 ("build it with S3 Vectors in Mumbai and deploy to dev"). Prod waits for a separate yes.

## Goal
One shared document index on Amazon S3 Vectors serves the chat, the upload pipeline and the deploy. The SQLite
index file and the Postgres document index leave the code.

## Changes
| Where | Change |
|---|---|
| `agentic_reporting/doc_index.py`, `doc_search.py`, `vectors_memory.py` | The index on S3 Vectors; steps and access rules; a stand-in in memory for tests |
| `agentic_reporting/ingest/indexer.py`, `steps.py`, `handler.py` | An upload writes its own part of the index; the newest file wins |
| `infra/document_index.py`, `deploy.yml`, `promote.yml` | Make and fill the index before the plan, then check the golden questions |
| `infra/modules/app/doc_index.tf`, `infra/bootstrap/` | The chat may read, the pipeline may write, the deploy may make and fill |
| Removed | `doc_index_pg.py`, `remote_index.py`, `eval/doc_index_bench.py`, the index in the zip and the image, `infra/demo/build_lambda.py` |
| Docs | ADR-0041 (replaces 0040), ADR-0042 (regions), ADR-0038, guides 12 and 13, runbook, README |

## Reuse
The search steps, fusion and access rules of the Postgres build; the script pattern of `infra/neptune_graph.py`.

## Proof
1. The contract tests pass on the stand-in and on the real service.
2. The golden questions on the real service: the right chunk in the top 5 for 14 of 14.
3. The whole test suite, lint, the module tests and the offline evals pass.
4. On dev: every example question, one upload, one removal, and one restricted document.

## Order of the release
1. The owner applies the bootstrap change. 2. Merge to `main`: dev deploys. 3. Check dev. 4. Prod only after a separate yes.

**Rollback:** promote the release before this one. It carries its own index file, and the old file in S3 is kept.

## Not now
- The sample warehouse and the forecast store are still SQLite files. They need their own plan.
- The chat still holds the product's own texts in memory, to match product names.
