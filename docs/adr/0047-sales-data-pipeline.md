# 47. How does sales data become a number we can trust, and trace?

**Status:** chosen 28 Dec 2026. Built and tested offline. Not deployed, and off by default.

**In one line:** Keep the original, clean it once, count that nothing was lost, then switch.

## The problem
Today the live site reads one ready-made file. Nobody can see which source row a number came from.
A bad file would have to be found by a person, after it went live.

## What we chose

```mermaid
flowchart LR
    I[File from an approved sender] --> R[Raw: exact copy and hash]
    R --> S[Silver: typed, one id, repeats out]
    S --> Q[Quarantine: bad rows and why]
    S --> G[Gold: agreed tables]
    G --> B{Do rows and money add up?}
    B -- yes --> L[Move one pointer: live]
    B -- no --> O[Old version stays, alarm]
```

- **Raw is never edited.** Each later layer can be made again from it.
- **Bad rows wait with a reason.** More than 5% bad rows in one file stops the load.
- **Money is exact.** Decimals, never floating-point numbers. Silver and gold must match to the last digit.
- **One pointer names the live version.** A run writes beside it, checks, then moves it.
- **Every gold row keeps its raw file and row number.**

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Apache Iceberg tables | It makes one table's change safe, not 14 tables' together, so we would still need the pointer. It also needs a library our image does not have |
| Amazon S3 Tables | Managed Iceberg: it looks after many small files. We have one file of about 2 MB for each table |
| Spark on Glue | Made for data that does not fit one computer. Ours is 210,049 rows; a whole run takes 6 seconds on a laptop |

## What it cannot do yet
- It has never run on AWS. The runbook lists the checks for the first run on dev.
- There is one source system. A second one, with its own product codes, needs a table that maps codes to ids.
- A file that is late waits quietly: the old version stays, but no alarm rings.

## Try it
```
python -m sales_pipeline copy-sample --store .sales
python -m sales_pipeline run --store .sales
python -m sales_pipeline trace --store .sales --order SO43697
```

## In short
> "I keep the original file, clean it into silver, and agree the numbers in gold. Each run counts rows and money
> again from the stored files. If they do not match, nothing goes live. Any number leads back to its raw row."

## New words
| Word | Meaning |
|---|---|
| raw, silver, gold | The exact copy, the clean rows, the agreed tables |
| quarantine | A side table where bad rows wait for a person |
| Parquet | A file format that stores a table by column, with its types |
| Glue Data Catalog | The AWS list of tables, their columns and where their files are |
| Athena | Runs SQL on files in S3; you pay for what each query reads |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**Where it is.** Code `sales_pipeline/`, contract `specs/sales_tables.yaml`, tables for people
[docs/data/sales_tables.md](../data/sales_tables.md), AWS `infra/modules/app/sales.tf`, runbook
[sales_pipeline.md](../runbooks/sales_pipeline.md).

**The steps.** land, plan, silver, gold, balance, publish, refresh. One Lambda function, one step per call. A state
machine calls them once a day. Every step can be repeated.

**The door.** A file enters raw only from a source in the contract, as a file name the contract knows, as UTF-8 text,
under 100 MB. The sample's files must also have the pinned sha256. A refused file is written down in `ops/refused_files/`.
The same table and hash twice is skipped. There is no virus scan: the files are text, and nothing opens them as a program.

**Where each raw row goes: exactly one place**

| Place | When |
|---|---|
| Silver | The row is good |
| Repeats | Same id and same values as an earlier row |
| Quarantine `bad_shape` | Not the file's number of fields |
| Quarantine `bad_value` | A required value is missing or not of its type |
| Quarantine `unknown_code` | The product, store, customer, date, territory, promotion or currency is not known |
| Quarantine `id_conflict` | Same id as an earlier row, other values |
| Quarantine `odd_price` | The price, or money for one unit, is 10 times above or below the usual; or the quantity is not above zero |
| Quarantine `odd_market_day` | A day of one territory in one channel is more than twice its best day so far (after 20 days of history) |

History means the good rows of files that arrived earlier. A file is so always judged in the same way, however often
a version is rebuilt. The first file has no history: its prices are compared with the products' list prices, and its market
days are not judged. The sample's files are pinned by hash instead.

**The balance, for each run** (`ops/run_balance/`)

| Check | Rule |
|---|---|
| Rows, for each file | raw = silver + quarantine + repeats |
| Rows, for each table | silver = gold |
| Money | silver = gold, exactly |
| Month totals | their sum differs from gold by at most half a cent for each row; units are equal |

Then the new version is compared with the live one. Total sales or rows moving more than 25% wait for a person.

**A person can decide** (runbook): accept a file's unusual values, withdraw a file, accept a version, roll back.
A version taken back is never published again by a run.

**Two runs at once.** Both write the same version, because a version is named after its files, decisions and rules.
The pointer moves only if nobody moved it since the run read it (S3 `If-Match`). A run that loses starts again from
"plan", at most 5 times.

**One formula for each number.** `monthly_sales` runs the governed SQL of `specs/metrics.yaml` as written. Money
goes in as whole ten-thousandths of a dollar, so sums are exact.

**Measured on the pinned files, 28 Dec 2026** (`python -m eval.sales_gold_eval`, `eval/results/sales_gold_same_answers.json`)

| What | Result |
|---|---|
| Rows raw / silver / gold | 210,049 / 210,049 / 210,049 |
| Sales rows | 121,253 (60,398 internet, 60,855 reseller), $109,809,274.2030 |
| Quarantine, repeats | 0, 0 |
| Answered golden questions | 27 (of 34 in the file; 35 SQL queries), 0 different answers |
| Cells of today's 14 tables, rebuilt from gold | 0 different |
| `monthly_sales` beside today's formulas, 6,618 groups | 33 sales and 30 margin values differ by one cent |
| Whole run, laptop | 6 s; 516 MB of memory at the peak |

The one-cent differences are exact half cents. Today's database adds floating-point numbers, so a half cent can round
either way there. Gold rounds it up. The live site does not use `monthly_sales`.

**Why the Glue tables read a copy.** The tables point at `live/`, a copy of the live version, and never move. So the
function needs no right to change the catalogue, and Terraform owns the tables alone. The price: the copy is made one
table after the other. In those seconds a query that joins two tables can see two versions, or fail once. A loader that
needs all tables of one moment reads `gold/live.json` and that version's folder.

**Personal data.** Raw keeps the customer file as it came, with invented names, e-mails and addresses. Silver and gold
never read those columns. No Glue table points at raw.

**Lake Formation is not built.** It is the AWS service that decides who may read which rows and columns. It would add: a
country manager sees only their country, a column can be hidden, and one rule covers Athena and every other tool. Today
the rule is simpler: whoever may read the bucket and the tables reads all of them.

**Cost when idle.** About 100 MB in S3, one short run a day, two alarms at $0.10 a month each: about $0.21 a month. No
server, cluster or crawler. A query bills at least 10 MB: about $0.00005.

**Later, when it is needed.** Each run rebuilds from all files. With years of daily files, only the new days should be
built. Old versions are kept, about 3 MB each for gold and 3 MB for silver; nothing deletes them.

</details>
