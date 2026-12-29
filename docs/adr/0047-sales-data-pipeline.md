# 47. How does sales data become a number we can trust, and trace?

**Status:** chosen 27 Dec 2026. On dev since 28 Dec 2026. Live on prod since 29 Dec 2026 ([the record](../runbooks/prod_and_deploys.md#record-the-move-of-29-dec-2026)).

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
    Q --> P[Alarm: a person looks]
```

- **Raw is never edited.** Each later layer can be made again from it.
- **Bad rows wait with a reason, and somebody is told.** The good rows go live. The run still ends as failed, so the
  alarm rings. More than 5% bad rows in one file stops the load.
- **A live sale never disappears by itself.** If a new version lacks one, it does not go live until a person says yes.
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
- It has run only on the sample company's files, on dev and on prod.
- There is one source system. A second one, with its own product codes, needs a table that maps codes to ids.
- A file that is late waits quietly: the old version stays, but no alarm rings.
- **An approved sender is only a folder name.** Whoever may write to `incoming/` can write to every sender's folder. What
  closes it: one role for each sender, which may write only below `incoming/<its name>/`. No sender has access yet.
- It does not compare `order_date` with `order_date_key`. A row where the two disagree is loaded.
- `incoming/` only grows. The function has no delete right, so somebody must empty it.
- A file's arrival time is the start of the run that found it, not the moment it was sent. Inside one run the order is
  the order of the names.
- The month check allows half a cent for each row, about $33 in all on the sample. A smaller fault in `monthly_sales`
  alone would pass. Money in `fact_sales` is checked to the last digit.
- The order of a file's columns is in the sample's loader (`samples/load_adventureworks.py`), not in the contract.
- The word `NULL` in a field, also written `Null`, is read as empty. A product with that name would have no name.
- Spaces at the start and the end of a field are cut off. Raw keeps them.
- A decision keeps its time and reason, not who made it. Only the AWS log of the call could say that.
- A new column at the end of a file waits for a person. The first design said it would be ignored; then a column in
  the middle would have shifted every value and nobody would have known.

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
under 100 MB, and not blank. The sample's files must also have the pinned sha256. A refused file is written down in
`ops/refused_files/`, and the run that first sees it ends as failed. A file that a person withdrew and that is sent again is
refused the same way. The same sales file twice is skipped. A full table is
different: the newest file **is** the table. So if A is sent, then B, then A again, the last A counts as new. There is no virus scan: the files are text, and nothing opens them as a program.

**Where each raw row goes: exactly one place**

| Place | When |
|---|---|
| Silver | The row is good |
| Repeats | Same id and same values as an earlier row |
| Quarantine `bad_shape` | Not the known number of fields. One field more (`extra_fields` in the contract) passes only in a file a person accepted; it is then ignored. Two rows on one line are never taken for a row with new columns |
| Quarantine `bad_value` | A required value is missing, or not written the way the source writes its type: `1_0`, `1e3` and `2026-01-31x` are bad |
| Quarantine `unknown_code` | The product, store, customer, date, territory, promotion or currency is not known; or a sales reason belongs to no internet order line |
| Quarantine `id_conflict` | Same id as an earlier row, other values |
| Quarantine `replaced` | It was live until a person accepted a correction. It asks nothing of anybody |
| Quarantine `odd_price` | The price, or money for one unit, is 10 times above or below the usual; or the quantity is not above zero |
| Quarantine `odd_market_day` | A day of one territory in one channel is more than twice its best day so far (after 20 days of history) |

The quarantine says which column is wrong and what was expected. It does not show the value: that could be personal. The
two history checks are the exception: they show the price, the quantity or the day's sales, beside the usual one. A row that
waits as `id_conflict` also says when its price is odd, so a person knows it before accepting the correction.

**The 5% limit.** A row that waits only because the row it belongs to waits is not counted: a sales reason of a
waiting sale, a sale of a waiting product. A row whose parent is nowhere is counted.

History means the good rows of files that arrived earlier. So the same files and the same decisions always judge a row
the same way, however often a version is rebuilt. The first file has no history: its prices are compared with the products' list prices, and its market
days are not judged. The sample's files are pinned by hash instead.

**The balance, for each run** (`ops/run_balance/`)

| Check | Rule |
|---|---|
| Rows, for each file | raw = silver + quarantine + repeats. The lines are counted by other code than the parser's |
| Separators, for each file | the number of `\|` characters is right for that many rows, so two rows read as one are found |
| Rows, for each table | silver = gold |
| Money | silver = gold, exactly |
| Month totals | their sum differs from gold by at most half a cent for each row; units are equal |

A version goes live only if this run's own record says `balanced` and gold still has the same rows and money. Then it is
compared with the live one. Total sales or rows moving more than 25%, or a live sale that is missing, wait for a person.

**When a person is called.** The run ends as failed and the alarm rings. **Once** for rows that did not wait in the live
version, and for a file the door refuses. **On every run**, until somebody acts, when nothing can go live: the load stopped,
the version was refused, it does not balance, or the rules are held.

**A correction to a row that is already loaded.** Same id, other values: a correction or a mistake, and code cannot tell
which. So the new row waits and the old one stays live. When a person accepts the file, its rows take the place of the old
ones, and each old row moves to the quarantine as `replaced`. Two different rows for one id inside one file still
wait, also when the file is accepted. Not chosen: "the last row wins". A sender's mistake would then change live sales
and nobody would know.

**A person can decide** (runbook): accept or withdraw a file, accept a version, take a decision back, roll back. A
decision keeps its time, its reason and the ones before it. A name nobody has is refused. So is withdrawing the only
file of a table, because every later load would then wait without an alarm.

**A yes to a version lasts until another version goes live.** The next day's file gives the version another name. The yes still counts when every file of
the accepted version is in the new one, the rules are the same, no other live sale disappears, and the totals are
within 25% of the accepted ones. Anything more is refused again. Once another version is live, the yes covers only the
exact version it was given for: by then sales are live that the person never saw.

**Roll back stays rolled back.** It withdraws the files the bad version had and the good one had not. If the code or the
contract changed between the two, it also holds this release: every run ends as failed until a new release, or until a
person lifts the hold. A run that is under way looks at the decisions again before it switches.

**Two runs at once.** Both write the same version, because a version is named after its files, decisions and rules.
The pointer moves only if nobody moved it since the run read it (S3 `If-Match`). A run that loses starts again from
"plan", at most 5 times.

**One formula for each number.** `monthly_sales` runs the governed SQL of `specs/metrics.yaml` as written. Money
goes in as whole ten-thousandths of a dollar, so sums are exact.

**Measured on the pinned files, 27 Dec 2026** (`python -m eval.sales_gold_eval`, `eval/results/sales_gold_same_answers.json`)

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
either way there. Gold rounds it away from zero. The live site does not use `monthly_sales`.

**Why the Glue tables read a copy.** The tables point at `live/`, a copy of the live version, and never move. So the
function needs no right to change the catalogue, and Terraform owns the tables alone. The price: the copy is made one
table after the other. In those seconds a query that joins two tables can see two versions, or fail once. A loader that
needs all tables of one moment reads `gold/live.json` and that version's folder.

**Personal data.** Raw keeps the customer file as it came, with invented names, e-mails and addresses. Silver and gold
never read those columns. No Glue table points at raw.

**What reaches AWS while it is off.** Two things. The next deploy builds a new pipeline image, because this package is in
it, and the forecasting, document and demand functions share that image. And when the owner applies the bootstrap lines, the
deploy role has the Glue and Athena rights from that moment, switched on or not.

**Lake Formation is not built.** It is the AWS service that decides who may read which rows and columns. It would add: a
country manager sees only their country, a column can be hidden, and one rule covers Athena and every other tool. Today
the rule is simpler: whoever may read the bucket and the tables reads all of them.

**Cost when idle.** About 100 MB in S3, one short run a day, two alarms at $0.10 a month each: about $0.21 a month. No
server, cluster or crawler. A query bills at least 10 MB: about $0.00005.

**Later, when it is needed.** Each run rebuilds from all files. With years of daily files, only the new days should be
built. Old versions are kept, about 3 MB each for gold and 3 MB for silver; nothing deletes them.

</details>
