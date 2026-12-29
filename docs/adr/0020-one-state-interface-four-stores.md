# 20. Where does the product keep its data, here and in the cloud?

**In one line:** One small interface with six methods and four stores. Files and rate limits have their own.

## The problem
The product keeps more data each week: runs, the audit, chat history, a spend counter.
Each piece had its own code.
The same code must run on a laptop, against a real database in tests, and on AWS.
On AWS it should cost money only when used.

## What we chose

```mermaid
flowchart LR
    A[Product code] --> B["One state interface, 6 methods"]
    B --> C["SQLite file, the local default"]
    B --> D["Memory, for tests"]
    B --> E["DynamoDB, in the cloud"]
    B --> F[Postgres with vector search]
    A --> G["Files: S3 or a local folder"]
    A --> H["Rate limits: DynamoDB on AWS, memory locally, Redis optional"]
```

- Six methods: put, get, query, delete, add, nearest. The owner comes first, always.
- Every item is JSON, saved as one string, so numbers come back exactly.
- "add" is a safe counter with limits, like "allow while today's calls are under 300".
- The defaults need no server: SQLite, a local folder, and memory.
- On a laptop one setting per store picks which one is used. The deployed service is wired to
  DynamoDB and S3 in code (`web_api.web_from_env`); no setting moves it to Postgres.

### Rate limits: where the count lives

| Setting `RATE_LIMIT` | Where | Used for |
|---|---|---|
| `memory://` | this one process | tests, a laptop |
| `dynamodb://<state table>` | the state table, shared | AWS: Terraform sets it on the chat Lambda |
| `redis://...` | a Redis server, shared | optional adapter: tested, not deployed |

One counter item per user, per minute: `pk = u:asha`, `sk = rate_limit#chat.<minute start>`.
One `UpdateItem` adds 1 and sets the TTL `expires`. Old counters delete themselves.

Why DynamoDB, not Redis, on AWS:
- One fewer service to run and pay for. The state table is already there.
- Every Lambda copy adds to the same count. Memory would give each copy its own count.
- About one write per question. No read: the write returns the new count.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| An ORM and a migrations tool | One table needs neither, and it would not cover DynamoDB |
| A separate vector database | One more service for a few hundred vectors per user |
| Redis for all data | Memory first, and a server to pay for even when idle |
| Redis for the rate limit on AWS | A server to run all day for one counter; DynamoDB does it per request |

## What it cannot do yet
- The deployed product has used real DynamoDB and real S3 since December 2026. The contract tests
  themselves still run on `moto`, a fake of AWS; they have not been run on a real table.
- The Postgres and Redis stores are tested in CI on real servers. Nothing deployed uses them.
- The audit, report files and chat sessions use them. The demo budget keeps its own counter.

## Try it
```
pip install -e ".[dev]"                                   # moto + fakeredis: the offline contract
pytest -q tests/core/test_store_contract.py tests/core/test_blobs.py tests/core/test_ratelimit.py -rs
```

## In short
> "Six methods cover every piece of state. Each is easy to build, and to test the same way,
> on all four back ends. The body is one JSON string, because the databases change numbers
> otherwise. We checked: 1e300 comes back from Postgres as a 301-digit integer."

## New words
| Word | Meaning |
|---|---|
| state | Data the product must remember between requests |
| interface | A fixed list of methods that every store must offer |
| method | One action, like put (save) or get (read) |
| back end (store) | One real place the data goes |
| SQLite | A database kept in one file, no server |
| DynamoDB | AWS's pay-per-request database |
| Postgres | A database server; pgvector adds search by meaning |
| S3 | AWS's file storage |
| Redis | A fast in-memory server, good for counters that expire |
| rate limit | At most so many requests per minute per user |
| JSON | A plain text format for data, like `{"text": "hi"}` |
| vector | A list of numbers that stands for a text's meaning |
| ORM, migrations | A library that maps tables to code, and a tool to change tables |
| CI | Tests that run on every change, on GitHub |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

> Updated 5 Dec 2026: the summary above reflects the current code; the text below is the original record.
> Later the same day the rate limit moved to DynamoDB on AWS (see "Rate limits on AWS" below).

**Status:** accepted · 2026-12-05

**Original title:** ADR-0020: One state interface, four stores; files and rate limits beside it

### Context
The product keeps more and more state: report runs, the audit, chat history, saved
questions, a daily spend counter, rate limits, published files. Today each piece has its own
SQLite code (`audit.py`, `checkpoint.py`) or an in-memory dict (`demo_api.MemoryBudget`),
plus one DynamoDB counter (`demo_api.DynamoBudget`).

It must run in three places with the same code:

* a laptop or CI, offline, with no server;
* a test of the real database engine (Postgres in CI);
* AWS, paying only when used.

And every item belongs to one owner (ADR-0019).

### Decision
**One small state interface, `StateStore`, with four back ends. Files go to a separate
`BlobStore`; rate limits to a separate `RateLimiter`.** Each store has one clear job.

#### The interface (`agentic_reporting/core/store/base.py`)
```python
put(owner, kind, key, body, options=PutOptions(create_only=False, expires_at=None)) -> bool
get(owner, kind, key) -> dict | None
query(owner, kind, *, newest_first=True, limit=50) -> [(key, body)]     # ordered by key
delete(owner, kind, key) -> bool
add(owner, kind, key, amounts, options=AddOptions(limits=None, expires_at=None)) -> dict | None
nearest(owner, kind, vector, k=3) -> [(key, body, cosine similarity)]
```

* **`owner` first, always.** No method reads across owners (ADR-0019).
* **The write options travel as one object** (`PutOptions`, `AddOptions`, since ADR-0039's
  house standard: at most five parameters). The rules below are the same.
* **Names are checked once**, in `check_names()`, by every back end: owner `org` or
  `u:<id>`; kind `[a-z][a-z0-9_]{0,31}`; key 1 to 200 characters, no `#`, no control
  characters.
* **The body is any JSON object** and round-trips exactly: floats, big ints, nested lists,
  unicode, `None`. NaN and infinity are refused (they are not JSON).
* **`create_only=True`** writes only if the key is free, atomically. It returns `False` and
  changes nothing if the item exists.
* **`query` orders by key**, in byte order on every back end. Callers that want time order
  use keys that sort by time. `limit` is capped at 200.
* **`expires_at`** (unix seconds): from that second on, the item is gone for `get`, `query`,
  `nearest` and `create_only`.
* **`add` is an atomic counter.** It adds each amount to a named counter, starting at 0.
  With `limits`, it adds only if, before the add, every limited counter is below its limit;
  otherwise it changes nothing and returns `None`. This is `DynamoBudget.admit()` made
  general: "admit a call while today's calls < 300 and today's spend < $1" is
  `add(ORG, "budget", day, {"calls": 1}, AddOptions(limits={"calls": 300, "usd": 1.0}))`.
* **`nearest`** scores one owner's items of one kind by cosine similarity to a vector, using
  the `"embedding"` list in each body. Items without one, or with another length, are
  skipped.

An item is a document (`put`) or a counter (`add`), never both. `add` on a document raises
`ValueError`.

**Why this small.** Six methods cover every piece of state on the list above. Each method is
easy to build on all four back ends, and easy to test the same way on all four. A richer
interface (filters inside bodies, joins, transactions across keys) would work on one back
end and be faked on the others.

#### One clear job per store

| Store | Job | URL |
|---|---|---|
| SQLite (`core/store/sqlite.py`) | the local default: one file, no server, standard library | `sqlite:///.agentic_reporting/state.sqlite` |
| Memory (`core/store/memory.py`) | tests and one-process demos | `memory://` |
| DynamoDB (`core/store/dynamodb.py`) | state in the cloud: pay per request, nothing to run, costs nothing when idle | `dynamodb://<table>` |
| Postgres + pgvector (`core/store/postgres.py`) | the same state on a real database engine, on a laptop or in CI, plus similarity search in SQL | `postgresql://...` |
| S3 (`blobs.py`, `S3Blobs`) | files: published reports, previews | `s3://<bucket>/<prefix>` |
| local folder (`blobs.py`, `LocalBlobs`) | files, locally | `file:///<folder>` |
| DynamoDB (`ratelimit.py`, `DynamoRateLimiter`) | the rate limit on AWS, in the state table, shared by every copy of the app | `dynamodb://<table>` |
| Redis (`ratelimit.py`) | the rate limit, shared: an optional adapter, tested, not deployed | `redis://...` |
| memory (`ratelimit.py`) | the rate limit in one process | `memory://` |

`open_store()`, `open_blobs()` and `open_limiter()` read `$STATE_STORE`, `$BLOB_STORE` and
`$RATE_LIMIT`. The defaults need no server and no extra package: SQLite, a local folder, and
memory. boto3, psycopg and redis are imported only when their back end is opened (a test
checks the default path imports none of them).

#### DynamoDB key design
* Partition key `pk` = the owner. Sort key `sk` = `"<kind>#<key>"`.
* `query` = `pk = :owner AND begins_with(sk, "<kind>#")`, with `ScanIndexForward` for the
  order. Kinds and keys never hold `#`, so the split back to `key` is safe.
* TTL attribute `expires`. DynamoDB deletes expired items late, so every read also filters
  on it, and a `create_only` put may replace an item that is expired but not yet deleted.
* Counters are numeric attributes `c_<name>`. `add` is one `UpdateItem` with `ADD` and a
  `ConditionExpression` (`attribute_not_exists(c_x) OR c_x < :limit` for each limit). One
  conditional write is atomic in DynamoDB: that is the whole point.
* Pay-per-request billing. `table_definition()` returns the `create_table` arguments, so the
  tests and later Terraform share one shape.

#### Why the body is one JSON string
DynamoDB's low-level API has no float type, and its resource API turns every number into
`Decimal`, also inside nested maps. Postgres `jsonb` turns numbers into `numeric`: we
checked that `1e300` comes back as a 301-digit integer. A JSON **string** round-trips
exactly on every back end. We never filter on fields inside a body, so nothing is lost.
Counters are the exception: they must be real numbers so the database can add them.

#### Why brute-force `nearest` is honest here
Memory, SQLite and DynamoDB score the owner's newest 200 items of the kind in plain Python.
We expect a user to have tens to a few hundred saved items. One search over 200 items of
1024 numbers took about 60 ms (memory store, reading the bodies included; measured once on
a laptop, not a benchmark). Fine for a chat turn. An index would add a moving part for
little gain.

pgvector starts to matter when one owner has many thousands of vectors, or when the search
must filter and rank in one query. Postgres overrides `nearest` with pgvector's `<=>`
(cosine distance), with `owner = %s AND kind = %s` in the WHERE clause. The vector column
has no fixed size, so any embedding model fits; the price is no vector index. Add a sized
column and an HNSW index when a kind grows past a few thousand items per owner.

#### Rate limits: fixed window
`allow(owner, name, limit, window_s) -> (allowed, seconds until the window ends)`. Every
call counts, refused ones too. In Redis the key is `rl:{owner}:{name}:{window_start}`;
`INCR` and `EXPIRE ... NX` go in one `MULTI`/`EXEC` transaction, so the expiry is set once,
on the first hit, and the key deletes itself. `EXPIRE NX` needs Redis 7.

#### Rate limits on AWS: DynamoDB (changed 5 Dec 2026)
On AWS the chat Lambda runs as several copies at once. A count in memory is per copy, so
with three copies a user could ask three times the limit. Terraform now sets
`RATE_LIMIT=dynamodb://<state table>` on the chat Lambda, and the count lives in the
state table:

| Attribute | Example | Meaning |
|---|---|---|
| `pk` | `u:asha` | the owner, as for every store item |
| `sk` | `rate_limit#chat.1800000000` | kind `rate_limit`, key `<name>.<window start>` |
| `c_count` | `3` | the count, a store-style counter (`c_<name>`) |
| `expires` | `1800000060` | the window's end: the table's TTL attribute |

One `UpdateItem` with `ADD #c :one SET #e = :end` and `ReturnValues=UPDATED_NEW`. DynamoDB
applies one update to one item atomically, so no count is lost between copies. The window
start is in the key, so an item TTL has not yet deleted is never read again. No new table
and no new IAM action: the chat role already has `dynamodb:UpdateItem` on the state table.
Redis stays as an optional adapter, tested by the same contract, but not deployed.

### Options rejected
* **An ORM (SQLAlchemy) and a migrations tool.** One table with five or six columns needs
  neither. An ORM would also not cover DynamoDB, the store that matters in the cloud.
* **A separate vector database** (a hosted vector service, or a second container). One more
  service to run, pay for and secure, for a few hundred vectors per user. pgvector is inside
  the database we already test against.
* **One table per kind.** A schema change for every new feature, and four back ends to
  change each time. One table keyed by `(owner, kind, key)` takes a new kind with no change.
* **Redis for all state.** Fast, but it is memory first: durable state would need
  persistence settings, and it is a server to run and pay for even when idle. It keeps the
  one job it is best at: counters that expire.

### Known limits (be exact about what ran where)
> The record of the day it was built. Since then CI runs the Postgres and Redis tests on real servers on
> every push, and the product runs on real DynamoDB and S3.

| Back end | Ran against | Not run against |
|---|---|---|
| Memory, SQLite | the full contract test, on this machine (Windows, Python 3.13) | |
| DynamoDB | `moto` 5.2.6, an in-process fake of AWS: every contract test except the thread hammer | **real DynamoDB: never** |
| Postgres + pgvector | a real **PostgreSQL 16.2 with pgvector 0.6.2**, started by hand on this machine from the binaries inside the `pgserver` 0.1.4 wheel, via `TEST_POSTGRES_URL`: the full contract, thread hammer and pgvector `nearest` included | Postgres 17 (the CI image); CI has never run |
| S3 | `moto` only | **real S3: never** |
| Redis | `fakeredis` 2.41.0, an in-process fake | **a real Redis server: never**; CI has never run |
| DynamoDB rate limit | a small in-memory fake (the full limiter contract, thread hammer included) and `moto` (the update shape, and the item read back by `DynamoStore`) | **real DynamoDB: never**; set `TEST_DYNAMODB_TABLE` to run the contract on a real table |

* **The DynamoDB thread hammer is skipped.** Under 8 threads, moto let 51 adds past a limit
  of 50: moto does not serialise concurrent conditional writes. Real DynamoDB does, by its
  documented behaviour, but no test here shows it.
* **CI has never been run.** The `stores` job (Postgres `pgvector/pgvector:pg17` and
  `redis:7` as service containers, with `TEST_POSTGRES_URL` and `TEST_REDIS_URL` set) is
  written but unproven.
* `pgserver` is not a declared dependency: it has no Python 3.13 wheel, so it does not
  install into this project's environment. Its Postgres binaries were used by hand only.
* A DynamoDB item is at most 400 KB, so a body must stay under that. Long reports go to the
  blob store, not the state store.
* Brute-force `nearest` scores only the newest 200 items of a kind (by key).
* A DynamoDB `add` on an item that has expired but not yet been deleted removes it with a
  conditional delete and starts again from zero. Tested on moto only.
* The fixed-window rate limit lets up to `2 x limit` calls through in a burst that straddles
  two windows.
* Nothing in the product calls these modules yet. The next packages wire the audit, chat
  history, the demo budget, report files and rate limits to them.

### How to run it
```
pip install -e ".[dev]"                                   # moto + fakeredis: the offline contract
pytest -q tests/core/test_store_contract.py tests/core/test_blobs.py tests/core/test_ratelimit.py -rs

pip install -e ".[dev,postgres,redis]"                    # against real servers
TEST_POSTGRES_URL=postgresql://user:pw@localhost:5432/throwaway \
TEST_REDIS_URL=redis://localhost:6379/0 \
pytest -q tests/core/test_store_contract.py tests/core/test_ratelimit.py -rs

python -c "from agentic_reporting.core.store import open_store; s = open_store('memory://'); \
s.put('u:asha', 'note', 'k1', {'text': 'hi'}); print(s.query('u:asha', 'note'))"
```
The Postgres URL must name a throwaway database with pgvector available; the tests create
the `state` table and write rows under fresh random owners.

</details>
