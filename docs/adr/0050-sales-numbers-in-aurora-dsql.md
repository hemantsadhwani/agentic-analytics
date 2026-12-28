# 50. Where does the live site read its sales and forecast numbers?

**Status:** chosen 28 Dec 2026. Built and tested on a laptop with a local Postgres. Not run on Aurora DSQL yet.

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
- It has not run on Aurora DSQL. The 23 Dec test there used other code.
- An app that started before a new version reads the old one until it restarts. The newest three versions are kept.
- A few old SQL forms are refused, such as `julianday`. The model then gets its one repair turn.

## Try it
```
SALES_WAREHOUSE_URL=postgresql://... python -m eval.warehouse_parity_eval
```

## In short
> "The model writes one kind of SQL. Code checks it, translates it, and runs it on Aurora DSQL. I ran every query we
> ever stored on the old file and on the new database. The only differences were one cent, on an exact half cent."

## New words
| Word | Meaning |
|---|---|
| Aurora DSQL | An AWS database with no server to run. It speaks Postgres's SQL, and you pay for each query |
| schema | A named folder of tables inside a database. Each version has its own |
| view | A saved query that looks like a table. Here it gives new tables their old names |
| names file | A small file with every table's columns and all the names, but no sale and no customer |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**The proof, 28 Dec 2026, local Postgres 16.** 525 different statements stored in `eval/datasets` and `eval/results`: golden
queries, and SQL that models wrote in past runs.

| Result | Statements |
|---|---|
| Same answer | 461 |
| Same rows in another order (the query asked for none) | 10 |
| Same but for one cent, on an exact half cent (2 or 3, it changes from run to run) | 2 |
| Refused only by the warehouse | 4 |
| Refused by today's file too | 48 |
| **Any other difference** | **0** |

Of the 4, one is an attack that asks for the list of tables, and three compare a product's number with its text code.
SQLite answers those three with nothing, or zero.

**The three stages** (`infra/modules/app/warehouse.tf`, variable `sales_warehouse`)

| Stage | What exists | Who reads it |
|---|---|---|
| `off` (default) | nothing | - |
| `load` | the cluster; the sales pipeline fills it | nobody |
| `read` | the same | the site, reports, forecasts, the demand agent |

Going back is this one word and a deploy: the packed file is still in the app.

**Forecasts** go the same way. The pipeline writes a run into its own schema. The store file in S3 keeps its place and its
tables, but no rows, and says which schema holds the run. The five forecast tools are unchanged; their tests run on both.

**What the translation adds to `sqlglot`** (`agentic_reporting/postgres_sql.py`)

| SQLite | Postgres |
|---|---|
| `ROUND(x, 2)` on a floating-point number | through an exact number, then back |
| `strftime('%Y-W%W', d)` | week number worked out by hand: Postgres has no `%W` |
| `date(d, '+1 month')` from 31 January | 3 March, as in SQLite |
| `LIKE` | `ILIKE`: SQLite ignores upper and lower case |
| an alias in `WHERE`, `HAVING`, `ORDER BY` | its expression |
| `SUM(Channel = 'Internet')` | true counted as 1 |

**Aurora DSQL's own rules.** At most 3,000 rows change in one transaction, so rows go in batches of 2,000. A connection
lives 60 minutes; ours are closed after 50. The first statement after a table change can fail with error 40001; it is
tried again, four times in all.

**Files.** Reading: `agentic_reporting/warehouse.py`. Writing: `agentic_reporting/warehouse_write.py`,
`sales_pipeline/warehouse_load.py`, `sales_pipeline/names_file.py`, `forecasting/warehouse_store.py`.

</details>
