# 40. Where does the document search live when one file is not enough?

**Status:** built and measured on 23 Dec 2026, never deployed. **Replaced by [0041](0041-document-index-on-s3-vectors.md)** the same day;
the code is in the git history (commit 6e85d0f). The rest of this page is as it was written. At that time the live product
searched a SQLite file, because its document set is small (139 chunks).

**In one line:** The same document search now also runs on Postgres with pgvector, chosen by one setting, and one set of tests holds both to the same behaviour.

## The problem
The document index was one SQLite file, and every search compared every vector.
That is right for a hundred chunks. It is slow for tens of thousands, and each copy of the service has its own file.
The guide named Postgres with pgvector as the bigger version, but nobody had built it.

## What we chose

```mermaid
flowchart LR
    Q[Question] --> F[One search flow: filter, two searches, join the lists]
    F -->|DOC_INDEX_URL not set| S[SQLite file, live today]
    F -->|DOC_INDEX_URL set| P[(Postgres with pgvector)]
    P --> C{Allowed rows, counted first}
    C -- up to 5,000 --> E[Compare every one]
    C -- more --> H[HNSW index]
```

- **One flow, two stores.** The order of steps and the access rules are written once (`doc_search.py`).
- **Filter first, then rank.** Who may read a chunk is part of the SQL condition. A hidden chunk never takes a rank.
- **Count, then choose.** Few allowed rows: compare them all. Many: use the approximate index.
- **One table per embedding model.** A new model never destroys the old index, so going back is free.
- **Safe with many copies.** Writers take turns, and readers see the old rows until the new ones are complete.

## What it showed

| 14 golden questions, real Titan embeddings | SQLite | Postgres |
|---|---|---|
| Right chunk in the top 5 | 14 of 14 | 14 of 14 |
| Right chunk ranked first | 14 | 14 |
| Correct answers, with the 5 "not found" questions (Gemma 3 12B, one run) | 19 of 19 | 19 of 19 |

| One search, made-up vectors, on a laptop | SQLite | Postgres | Same 20 nearest chunks |
|---|---|---|---|
| 118 chunks | **3 ms** | 30 ms | all |
| 1,000 chunks | **17 ms** | 30 ms | all |
| 5,000 chunks | 89 ms | **34 ms** | all |
| 15,000 chunks | 265 ms | **48 ms** | all |

**On our own small set Postgres is slower.** About 30 ms of each search is opening a connection. It wins from a few thousand chunks.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Move the live product to Postgres now | Ten times slower at 139 chunks, and a database to pay for |
| HNSW for every search | Behind a narrow filter it found 0 or 1 of 20 rows (below) |
| A separate vector database | One more system, and the access rules would live in two places |

## What it cannot do yet
- It is not deployed. The upload pipeline still writes the SQLite file; the chat copies its rows, on either store.
- The chat still holds the chunk list in memory, to match product names. That does not fit millions of chunks.
- Row-level security in the database is not built. The filter is in our query, so other code that reads the table sees every row.

## Try it
```
docker run -d --name pgvector-doc-test -e POSTGRES_USER=ci -e POSTGRES_PASSWORD=local-test-only \
  -e POSTGRES_DB=state_test -p 127.0.0.1:55432:5432 pgvector/pgvector:pg17
export TEST_POSTGRES_URL=postgresql://ci:local-test-only@127.0.0.1:55432/state_test
pytest -q -rs tests/data/test_doc_index_contract.py tests/data/test_doc_index_pg.py
python -m eval.rag_eval --fake --index-url $TEST_POSTGRES_URL
python -m eval.doc_index_bench --index-url $TEST_POSTGRES_URL
```

## In short
> "The document search runs on SQLite or on Postgres with pgvector, and the same tests prove both.
> We stay on SQLite, because at 139 chunks it is faster and costs nothing. Postgres wins from a few
> thousand chunks. The lesson was the filter: an approximate index behind a narrow filter loses rows,
> so we count the allowed rows first and compare them all when they are few."

## New words
| Word | Meaning |
|---|---|
| pgvector | A Postgres extension that stores vectors and finds the nearest ones |
| HNSW | A graph of near neighbours: finds close vectors fast, without comparing them all, so it can miss some |
| iterative scan | HNSW keeps reading until it has enough rows that pass the filter |
| tsvector, GIN | Postgres's word list for a text, and the index that searches it |
| advisory lock | A named lock in the database: one writer at a time |
| row-level security | The database itself hides rows from a user, whatever the query says |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

### Code
`agentic_reporting/data/doc_search.py` (shared), `doc_index.py` (SQLite, `open_index`), `doc_index_pg.py` (Postgres).
Tests: `tests/data/test_doc_index_contract.py` (both stores), `tests/data/test_doc_index_pg.py`. CI: job `stores`.

### The table
- `docs_<index name>_<model>_<hash of model and vector size>`. The index name must match `[a-z][a-z0-9_]{0,23}`; it goes into
  SQL text, so anything else is refused. Every other value is a parameter.
- `embedding vector(n)` with an HNSW cosine index (pgvector's defaults, `ef_search` 100); `entities` and `meta` as `jsonb`;
  `words`, a generated `tsvector` with a GIN index.
- Punctuation becomes a space before `to_tsvector`: Postgres reads "Mountain-200" as "mountain" and "-200", so "200" found nothing.
- A NUL character, which some PDFs contain, is stored as a space: Postgres text cannot hold it.

### Search
- Allowed rows are counted up to 5,001. Up to 5,000 (`EXACT_ROWS`): every row is compared. More: HNSW with
  `hnsw.iterative_scan = strict_order` (needs pgvector 0.8 or later), at most 20,000 rows read. Fewer than 20 rows back: every row is compared after all.
- Measured once on 20,000 made-up chunks of 512 numbers, 20 questions, median, without the connection:

| Rows the filter leaves | Compare all | HNSW, iterative | HNSW alone |
|---|---|---|---|
| 19,800 | 35 ms | 3 ms, the same 20 rows | |
| 40 | 4 ms | 29 ms, 94% of the right rows | 0 or 1 of 20 rows |

- **Postgres's own planner did not use HNSW.** It guessed that the filter on `meta` leaves 1.5% of the rows when it leaves 99%, and read
  the whole table. The rows are already counted, so that one query runs with `enable_sort = off`, which leaves the index as the only plan.
- **Keyword rank: `ts_rank`.** Postgres has no BM25. Right chunk first on the 14 questions, keyword search alone, without the product filter:
  BM25 14, `ts_rank` 14, `ts_rank_cd` 13. With the filter all three gave 14. Neither Postgres function knows that a rare word says more than a
  common one, so expect a gap on a larger set. Compared with a one-off script on 23 Dec 2026.
- The top 5 of the two stores shared 45 of 49 chunks on the golden questions; the order of the lower places differs.

### Writing
- `sync` is one transaction under an advisory lock per table. Four copies that start together embed the text once.
- Rows from `adopt` are marked `uploaded`; `sync` leaves them alone. A row that is already the same is not written again.
- If every uploaded document was deleted while no copy was running, the next copy removes the leftover rows (`remote_index`). A failed
  check of S3 removes nothing.
- Two versions of the code with different chunks share one table: the last one to start wins.
- Filling the index one row at a time took about 1 ms a row: 20 s for 20,000.

### Connections
One per operation, so Aurora Serverless can pause when nobody asks. The wait for a connection is 60 s unless the address sets
`connect_timeout`, because a paused database needs time to resume. **Never run against Aurora.** Connecting to the local
container took 31 ms (median of 30; 7 to 32 ms).

### Before it could be deployed
`psycopg` is not in the service image. It needs a database per environment, a private network path to it, its password in
Secrets Manager, and a role that may create tables on the first start.

### Numbers
`eval/results/rag_index_sqlite_titan_2026-12-23.json`, `rag_index_postgres_titan_2026-12-23.json` (about $0.001 a run),
`doc_index_bench_2026-12-23.json`. Laptop: Windows 11, Postgres 17.12 and pgvector 1.0.0 in Docker. The build times in the two Titan files
are mostly waiting for the embedding model; they do not compare the stores.
The SQLite index did not change: before and after the split, 1,500 random searches gave the same output, byte for byte.

</details>
