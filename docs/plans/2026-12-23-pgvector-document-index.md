# Plan: a Postgres and pgvector version of the document index

**Size:** feature (a new module behind an existing interface; nothing is deployed)
**Date:** 2026-12-23
**Status:** built and tested on 23 Dec 2026, then replaced the same day by [Amazon S3 Vectors](2026-12-23-document-index-on-s3-vectors.md). Approved by the owner the same day ("build the pgvector
document search"). Push and merge wait for a separate yes.

## Goal
The document search runs on SQLite (today) or on Postgres with pgvector, chosen by one address, and one set of tests
proves that both give the same behaviour.

**pgvector** is a Postgres extension that stores vectors and searches them by meaning.

## Why
The guide says the enterprise version is Postgres with pgvector. Until now only the state store had one
(`store/postgres.py`). The document index was SQLite only. This plan makes the sentence true.

## Changes
| File | Change |
|---|---|
| `agentic_reporting/doc_search.py` (new) | What both indexes share: the result types, rank fusion, who may read a chunk, and the one `retrieve` flow |
| `agentic_reporting/doc_index.py` | Keeps the SQLite part only; the same names still import from here |
| `agentic_reporting/doc_index_pg.py` (new) | The Postgres part: one table per index and embedding model, keyword and vector search in SQL |
| `agentic_reporting/chat.py` | `documents_for` opens Postgres when `DOC_INDEX_URL` is set, else SQLite as today |
| `tests/test_doc_index_contract.py` (new) | The same tests on both; Postgres skips without `TEST_POSTGRES_URL` |
| `eval/rag_eval.py` | `--index-url` runs the golden questions on Postgres |
| `eval/doc_index_bench.py` (new) | Time and recall of both at growing sizes |
| `.github/workflows/ci.yml` | The `stores` job runs the new tests and the golden questions on a real Postgres |
| `docs/adr/0040`, guide 12 and 13, README, code map | The decision, the measured numbers, and what is not deployed |

## Reuse
The connection and vector-text pattern of `store/postgres.py`; the CI database of the `stores` job; the golden questions.

## Proof
1. `pytest tests/test_doc_index_contract.py` with a real Postgres: every test on both stores, none skipped.
2. The existing index tests pass unchanged: the SQLite behaviour did not move.
3. `python -m eval.rag_eval --fake` with and without `--index-url`: the same score.
4. The same questions with the real embedding model on both: recall in the top 5, side by side.
5. `make lint`.

## Out of scope
- No database on AWS. The live product keeps SQLite: its document set is small.
- The upload pipeline still builds the SQLite file; the chat copies its rows, on either store.
- Row-level security in the database. The reader filter stays in the query, before ranking.

## Record (23 Dec 2026)
**What changed.** As planned, plus four things the build found:
- Postgres's planner ignored the HNSW index behind the reader filter. That query now rules out the scan-and-sort plan.
- A new copy of the service now removes uploaded rows whose documents were all deleted while no copy was running (`remote_index.py`).
- A Cohere embedder stated 512 numbers when the model returns 1,024; the table takes its size from that (`embeddings.py`).
- `deploy.yml` lists `doc_search.py` beside `doc_index.py` as an input of the live graph tests.

**Why.** To make the guide's sentence about Postgres true, and to know at what size it pays.

**Proof.** Contract and Postgres tests pass on a real Postgres, no Postgres test skipped; eight deliberate breakages of the Postgres code were
each caught by a test. Golden questions: the same score on both stores, with the fake and with the real embeddings.
Numbers: [ADR-0040](../adr/0040-document-index-on-postgres-with-pgvector.md).
