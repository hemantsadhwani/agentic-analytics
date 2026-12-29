# 41. Which store holds the document search?

**Status:** chosen 23 Dec 2026. Replaces [0040](0040-document-index-on-postgres-with-pgvector.md).
Built and tested on the real service. On dev and prod: not yet.

> The first chat function, `aref-<env>-chat` (a zip), is named below. The code was removed on 29 Dec 2026; the last commit that held it is fbe6688.

**In one line:** Amazon S3 Vectors holds the document search: one shared index, no server, and almost no cost while nobody asks.

## The problem
The document index was a SQLite file inside each copy of the service.
Every copy held its own version, and a new upload reached them minutes later.
A real company has many copies and many uploads. It needs one shared index.

## What we chose

```mermaid
flowchart LR
    D[Each deploy: the product's own texts] --> I[(One index in S3 Vectors)]
    U[Upload pipeline: each document's own part] --> I
    Q[Question] --> F[Filter: who may read it]
    F --> I
    I --> K[Keyword list + meaning list]
    K --> J[Join the lists, top 5 to the model]
```

- **One index for every copy.** An upload or a removal counts from the next question.
- **Every document is its own part.** Two uploads at once cannot undo each other.
- **Who may read a chunk is checked twice:** in the store before ranking, and in our code after it.
- **Keyword and meaning search run at the same time.** Our code joins the two lists, as before.
- **There is no second store to fall back to.** If the bucket is not set, the service does not start.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| The SQLite file | One file per copy of the service; not a shared store |
| Postgres with pgvector on Aurora | It bills by the hour while awake: about $5 a month per environment at two hours a day |
| OpenSearch Serverless | A full search engine: far more than 220 chunks need |

## What it cannot do yet
- The nearest-vector search is approximate. On our golden questions it lost nothing.
- During an update a reader can see old and new chunks of one document for a moment.
- The chat still holds the product's own texts in memory, to match product names.

## Try it
```
pytest -q tests/test_doc_index_contract.py                          # the stand-in in memory
TEST_VECTOR_BUCKET=<a test bucket> pytest -q tests/test_doc_index_contract.py     # the real service too
python infra/document_index.py show --env dev                       # what each part holds
```

## In short
> "The document search runs on Amazon S3 Vectors: keyword and vector search with access filters, and
> no idle cost. We built Postgres with pgvector too and measured both. S3 Vectors won because it is
> shared by every copy, needs no server, and costs under a dollar a month at our size."

## New words
| Word | Meaning |
|---|---|
| vector | A list of numbers that stands for a text's meaning |
| BM25 | The usual way to rank texts by shared words |
| rank fusion | Joining two ranked lists by position, not by score |
| part | The rows of one owner: the deploy, or one uploaded document |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

### What was measured (23 Dec 2026, Mumbai, real Titan embeddings, from a laptop)

| Check | Result |
|---|---|
| Right chunk in the top 5, 14 golden questions | 14 of 14 |
| Correct answers with Gemma 3 12B, 19 questions (5 have no answer in the texts) | 19 of 19 |
| One question, both searches at once (40 runs) | median 98 ms, 95th percentile 102 ms |
| First fill: 139 own chunks and dev's one uploaded price list (81 chunks) | 22 s, $0.0001 |
| A second fill with nothing changed | 0.3 s, nothing embedded |

File: `eval/results/rag_index_s3_vectors_titan_2026-12-23.json`. The SQLite file answered in about 3 ms; the
network is the difference. A document answer takes about 700 ms, most of it the model.

### Price (AWS price list, 23 Dec 2026, Mumbai and Tokyo the same)
$0.0027 per 1,000 queries, $0.066 per GB a month stored, $0.219 per GB written. A question makes two queries.

### Code
`agentic_reporting/doc_index.py` (the index), `doc_search.py` (steps, fusion, access rules), `vectors_memory.py`
(the stand-in for tests, the offline evals and the fake provider; never used with a real embedder),
`ingest/indexer.py` (an upload's part), `infra/document_index.py` (makes and fills the index).
Terraform `infra/modules/app/doc_index.tf`: names and rights.

### Rules
- **Name:** `docs-<database>-<model>-<hash of model and vector size>`. A new embedding model gets a new index; the old one stays.
- **Bucket:** `aref-<env>-vectors-<account>`, in `DOC_INDEX_BUCKET`.
- **Filter:** every row carries `readers`. An open text says `all`. A row without readers matches nobody. An upload
  that does not name its readers is refused before anything is written.
- **`$in` on a list matches when any value does**, a second write to a key replaces the row, and a write is visible at once.
  AWS's pages do not say the first two; the contract tests prove them on the service.
- **Limits:** 500 rows a write, 100 a read, 1,024 characters of query text, 100 filter values, 2,048 bytes of
  filterable data a row. Our largest row has 955. A text that names some fifty products keeps the first names for the filter.
- **Equal distances** come back in any order, so equally near chunks are sorted by id.
- **The searches use our own fusion**, not the service's hybrid mode: an answer shows both ranks, and extra queries add lists.

### Two runs at once
A document's chunk file in S3 decides. After writing, the pipeline reads the index part and the file again. If
either differs, it does the work again, up to four times. So the newest file wins whichever run ends last. A failed run puts
the previous files back and brings the index back in step with them.

### Deploy and rollback
`deploy.yml` and `promote.yml` run `infra/document_index.py fill` before the plan. It embeds only new or changed text, adds uploads
the index lacks, and fails if a golden question no longer finds its chunk. The release before this one carries its
own index file, and the old file in S3 is kept, so a rollback still works.
The older zip function (only a fallback now) uses Lambda's own AWS library, which was not checked for text search.

</details>
