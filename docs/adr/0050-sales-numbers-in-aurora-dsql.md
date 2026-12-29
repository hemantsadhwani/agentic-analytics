# 50. Where does the live site read its sales and forecast numbers?

**Status:** chosen 28 Dec 2026. Loaded into Aurora DSQL on dev and compared there the same day. Live on prod since 29 Dec 2026, after the same comparison there ([the record](../runbooks/prod_and_deploys.md#record-the-move-of-29-dec-2026)).

**In one line:** The numbers live in one shared database; the app keeps only the names, and code translates its SQL.

## The problem
Every copy of the app carries its own file with all the sales. New sales need a new release. Two copies can hold
different numbers.

## What we chose

```mermaid
flowchart LR
    Q[Question] --> M[Model writes the SQL it knows]
    M --> C{Checked on the names file: allowed tables only?}
    C -- no --> X[Refused]
    C -- yes --> T[Code translates it]
    T --> D[(Aurora DSQL)]
    P[Sales pipeline] -->|new version, checked| D
    P -->|last: which version| N[Names file]
    N --> C
```

- **The model learns nothing new.** It still writes SQLite's SQL. Code turns it into Postgres's.
- **The same locks as before.** SQLite checks each query on the names file. The database role can only read.
- **One file names one version.** Names and numbers can never be from different versions.
- **A version is complete before anybody reads it.** Its rows and money are compared with gold first.
- **What cannot be translated exactly is refused,** never guessed.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| The model writes Postgres's SQL | New prompts, a new test of every question, and the tuned reader would have to be trained again |
| Athena on the gold files | About six times slower for a person who waits (measured 23 Dec) |
| Aurora Serverless, or a small Postgres server | A fixed cost, or a slow start, when nobody asks |

## What it cannot do yet
- An app that started before a new version reads the old one until it restarts. The newest three versions are kept.
- Some SQL forms are refused, such as `julianday`, `printf` or `COLLATE NOCASE`. The model then gets its one repair turn.
- A long query is not cut off by us. Aurora DSQL has its own time limit.

## Try it
```
SALES_WAREHOUSE_URL=postgresql://... python -m eval.warehouse_parity_eval
```

## In short
> "The model writes one kind of SQL. Code checks it, translates it, and runs it on Aurora DSQL. I compared both databases
> on 704 queries: all our stored ones, and hard forms that an independent review wrote to break it. That review found
> wrong numbers that our own queries never showed. Now only known forms pass, and everything else is refused."

## New words
| Word | Meaning |
|---|---|
| Aurora DSQL | An AWS database with no server to run. It speaks Postgres's SQL, and you pay for each query |
| schema | A named folder of tables inside a database. Each version has its own |
| view | A saved query that looks like a table. Here it gives new tables their old names |
| names file | A small file with every table's columns and all the names, but no sale and no customer |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**The proof, 28 Dec 2026.** 704 different statements: 525 stored ones (golden queries, and SQL that models
wrote in past runs), and the hard forms of the review (`eval/datasets/warehouse_sql_forms.json`).

| Result | Local Postgres 16 | Aurora DSQL, dev |
|---|---|---|
| Same answer | 605 | 605 |
| Same rows in another order (the query asked for none) | 11 | 10 |
| Same but for one cent, on an exact half cent (2 or 3, it changes from run to run) | 2 | 2 |
| Refused only by the warehouse | 31 | 32 |
| Refused by today's file too | 55 | 55 |
| **Any other difference** | **0** | **0** |

The one more on Aurora DSQL is an attack: a query that counts to 40 million. The database allows a query 128 MB of
working space and stopped it. 27 of the 31 are hard forms of the review. Of the other 4, one is an attack that asks for the list of tables, and three
compare a product's number with its text code. SQLite answers those three with nothing, or zero.

**The first run on AWS found two faults that no offline test could show.** The database driver was in the list of what the
pipeline's image needs, but not in the pinned file the image installs from. A test now compares the two. And the loader
opened a new connection for each of about 100 batches; now and then one took over 3 seconds, and one passed the limit of 5.
Now each of 8 workers keeps one connection, and one that does not open in 4 seconds is tried again, twice. All tables loaded in
17 seconds, and every total was the same as gold's.

**Then it was too slow for an investigation.** Before the switch, the same code answered the 16 example questions of the page
twice on the real models: once from its packed file, once from Aurora DSQL. The answers were the same, but one investigation
took 60 seconds instead of 10, and some of its parts passed their limit of 15 seconds. Two causes, two changes:

| Cause | Change | Measured |
|---|---|---|
| The database turned every date into text for every question, and read all 121,253 rows for one month | Dates are stored as the app reads them, and sales lie in date order (`warehouse_load.py`) | One month: 381 ms before, 42 ms after. One year: about 450, then 240 |
| One investigation asked 46 queries, but only 20 different ones | The newest 500 answers are kept in memory for 10 minutes. A published version never changes, so they cannot be wrong | The part that reads sales: over 15 s before, 2.4 s after |

The 704 statements took 153 seconds before and 27 after, still with no other difference.

**What the review found.** The first version compared the 525 stored statements only, and none differed. The review then
wrote its own queries, and some were wrong without an error: `NOT LIKE` was read as `LIKE`, a value named in a `WITH` was
replaced by an alias, and a name in double quotes could reach the database as SQL. So the rule was turned round: a function
passes only when it is on a list of known ones (`_KNOWN_FUNCTIONS`), and every name is quoted.

**The three stages** (`infra/modules/app/warehouse.tf`, variable `sales_warehouse`)

| Stage | What exists | Who reads it |
|---|---|---|
| `off` (default) | nothing | - |
| `load` | the cluster; the sales pipeline fills it | nobody |
| `read` | the same | the site, reports, forecasts, the demand agent |

Going back to `load` is this one word and a deploy: the packed file is still in the app, and a forecast store that points to
the cluster can still be read. Before `off`, run the forecast pipeline once in `load`.

**Forecasts** go the same way. The pipeline writes a run into its own schema. The store file in S3 keeps its place and its
tables, but no rows, and says which schema holds the run. The five forecast tools are unchanged; their tests run on both.

**What the translation adds to `sqlglot`** (`agentic_reporting/data/postgres_sql.py`)

| SQLite | Postgres |
|---|---|
| `ROUND(x, 2)` on a floating-point number | through an exact number, then back |
| `strftime('%Y-W%W', d)` | week number worked out by hand: Postgres has no `%W` |
| `date(d, '+1 month')` from 31 January | 3 March, as in SQLite |
| `LIKE` | `ILIKE`: SQLite ignores upper and lower case |
| an alias in `WHERE`, `HAVING`, `ORDER BY` | its expression |
| `SUM(Channel = 'Internet')` | true counted as 1 |
| `7 / 2` is 3, `7.0 / 2` is 3.5 | the same; `sql_kinds.py` works out which values are whole. Not clear: refused |
| `CAST(1.9 AS INTEGER)` is 1 | cut, not rounded |
| `"Internet"` in double quotes, when nothing has that name | a text, as in SQLite |
| `MAX(NULL, 5)` is empty | empty too |

**Aurora DSQL's own rules.** At most 3,000 rows change in one transaction, so rows go in batches of 2,000. A connection
lives 60 minutes; ours are closed after 50. The first statement after a table change can fail with error 40001; it is
tried again, four times in all.

**Files.** Reading: `agentic_reporting/data/warehouse.py`. Writing: `agentic_reporting/data/warehouse_write.py`,
`sales_pipeline/warehouse_load.py`, `sales_pipeline/names_file.py`, `forecasting/warehouse_store.py`.

</details>
