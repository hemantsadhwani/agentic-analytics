# 14. What does "sales" mean when no channel is named?

**In one line:** A plain word like "sales" means the company total, from one view over both channels.

## The problem
The database has two sales tables: online orders and bike-shop orders.
Every plain "sales" question asked back "internet or reseller?".
A real user means the whole company.
And the two channels stop on different days, so "this quarter" could hold online sales only.

## What we chose

```mermaid
flowchart LR
    A[Online sales table] --> C["One sales view, both channels"]
    B[Bike-shop sales table] --> C
    C --> D[Company total metrics]
    D --> E[Count back from the earlier last date]
    E --> F[Answer says when a channel has no data]
```

- A view stacks both channels into one table. It stores no rows.
- "Sales", "revenue", "orders", "units" and "profit" now mean company totals.
- "Profit" means gross margin: sales minus product cost. Every answer says so.
- "This quarter" counts back from 2013-11-29, the last day both channels have data.
- Word order counts: "total sales by reseller" is no longer "reseller sales".

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Ask "which channel?" every time | The user already answered, by not naming one |
| Let the model stack the two tables | It could line up the wrong columns, and no check would see it |
| Two model-written queries, added in code | Two calls, two chances to differ |

## What it cannot do yet
- "Sales on the internet" no longer matches online sales. It is refused.
- "How much did we sell" has no metric word, so it is not understood.
- A database built before this change needs the view added once.

## Try it
```
python -m samples.load_adventureworks --views-only     # once, on a database built earlier
python -m agentic_reporting.agents.sales_chat.chat --db samples/adventureworks.sqlite "What were sales in Canada last month?"
```

## In short
> "I put one view in the database that stacks online and reseller sales, declared once and
> used by chat and forecasting. The channels end on different days, so answers count back
> from the earlier date, 2013-11-29, and say so. Profit is gross margin, and the bot states
> that with every answer."

## New words
| Word | Meaning |
|---|---|
| channel | A way we sell: online (internet), or through bike shops (resellers) |
| view | A saved query that looks like a table. It stores no rows |
| metric | A business number with one agreed formula |
| gross margin | Sales amount minus the standard cost of the products sold |
| reseller | A shop that buys from us and sells to customers |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**Status:** accepted · 2026-12-05

**Original title:** ADR-0014: One sales view, company totals, and the "complete through" date

### Context
The product's test question is "profit of one product line this quarter and last year".
The chatbot could not answer it, for three reasons:

1. **No company total.** The warehouse has two sales tables: internet (online orders) and
   reseller (bike shops). "Profit" or "sales" with no channel word asked "internet or
   reseller?" every time. A real user means the whole company.
2. **Two periods in one question.** There was no rule for it. That is ADR-0015.
3. **The channels stop on different days.** Internet data runs to 2014-01-28. Reseller data
   stops on 2013-11-29. A "this quarter" that ends in January would hold internet sales only,
   and the answer would not say so.

Words used below:

* **View:** a saved SELECT that looks like a table. It stores no rows.
* **Fact table:** a table of events (one row per order line). **Dimension:** a table that
  describes them (product, territory).
* **Gross margin:** sales amount minus the standard cost of the products sold.

### Options considered
* **Ask "which channel?" every time.** Safe, but it asks a question the user already
  answered by not naming a channel. Rejected.
* **Let the model write the UNION of the two tables.** The model would decide which columns
  line up, and could get it wrong in a way no check sees. Rejected.
* **Two model-written queries, added in code.** Two calls, two chances to differ (one filter
  in one query, not the other). Rejected.
* **One view in the warehouse, declared once, used by everyone.** Chosen.

### Decision
**One conformed view.** The loader (`samples/load_adventureworks.py`) creates `FactSales`:
internet lines `UNION ALL` reseller lines, a first column `Channel` (`Internet` or
`Reseller`), then the 13 columns both tables share. It runs at the end of every build.
`python -m samples.load_adventureworks --views-only` adds it to an existing file. It drops
the view first, so it is safe to run twice.

**Declared joins.** A view has no foreign keys, so the schema graph cannot find its joins.
`specs/metrics.yaml` has a new `datasets:` section. It lists the view, its joins (fact
column → dimension key), and `complete_by: Channel`. A Pydantic model checks it (no unknown
keys; every join starts from the view). Only joins that are right for both channels are
listed: product, territory, promotion, currency, date. Customer and reseller are left out,
because each belongs to one channel only. `build_schema_graph` reads views as tables
(`view=True`) and adds these joins with `source: declared`. A dataset whose view is not in
the database is skipped, so the small synthetic samples work as before.

**Company-total metrics** on `FactSales`: `total_sales`, `total_orders`, `total_units`,
`total_gross_margin`, `gross_margin_pct` (100 × margin ÷ sales, one decimal). Each metric
now has an optional `unit` (`usd`, `count` or `pct`). ADR-0015 uses it to choose between a
change in percent and a change in percentage points. Order numbers never repeat across the
two channels (checked: 0 shared out of 31,455), so counting distinct orders over the view
is safe.

**Default meaning of a plain word.** "Sales", "revenue", "turnover" mean `total_sales`.
"Orders" means `total_orders`. "Units" means `total_units`. "Profit", "gross profit" and
"gross margin" mean `total_gross_margin`. A channel word picks the channel: "internet sales"
is `internet_sales`, because the longer phrase scores higher.

**What "profit" means here.** Gross margin: sales amount minus standard product cost. The
warehouse holds no operating costs (staff, rent, marketing), so this is not net profit. Tax
and freight are not counted either. This sentence is the metric's `description`, and the
chatbot shows it as an assumption with every answer.

**One ambiguity is kept,** so the ask-back path stays real: a bare "margin" asks "in dollars,
or as a percent of sales?". The four old "which channel?" ambiguities are removed.

**Phrase order counts.** A metric phrase now matches only when its words appear in the
question in the same order. Before, "total sales by reseller" matched the phrase "reseller
sales" (both words are there) and was answered as reseller sales. Now it is the company
total "by reseller". Internet sales have no reseller, so the reseller table is not
reachable from the view, and the existing fan-trap rule refuses the question.

**A view is not linked by its name.** "Sales" is in many column names ("sales territory").
The view is reached only through its metrics.

**The read-only authorizer and views.** SQLite reports a read made through a view against
the table underneath, with the view's name in the authorizer's last argument. A read is now
allowed when its table is allowed, or when it comes through an allowed view. With only
`FactSales` allowed, the view can be read; `FactInternetSales` cannot be read directly.

**Complete through.** Before, a metric's anchor (the date that "this quarter" counts back
from) was the largest date in its time column. For a dataset with `complete_by`, the anchor
is now the EARLIEST of the per-channel last dates: min(2014-01-28, 2013-11-29) =
2013-11-29. When the channels differ, the answer says so in plain words: "reseller data ends
on 2013-11-29, internet data on 2014-01-28; combined numbers stop at 2013-11-29". If a range
the user named runs past that date ("in 2013"), the answer says which channel has no data
after it. A one-channel metric keeps its own last date.

### Consequences
* "What were sales in Canada last month?" is now answered (company total, November 2013)
  instead of asking which channel.
* The forecasting panel reads the same view (ADR-0010's SQL now reads `FactSales`). A test
  proves the panel is unchanged, and that its total units equal the `total_units` metric over
  the same months. The data checks in `forecasting/checks.py` still use their own SQL over
  the two base tables, on purpose: an independent second path.
* The view must exist in the database file, because the app opens it read-only. A database
  built before this change needs `--views-only` once. Tests that need the view skip, with the
  reason, when it is absent.
* The phrase-order rule is stricter. "Sales on the internet" no longer matches
  `internet_sales`. It reads as the company total, and the word "internet" then links the
  internet sales table, which cannot be joined to the view without repeating rows. So the
  bot refuses with the double-counting message. "How much did we sell" has no metric word
  left and is not understood. Neither answers the wrong metric silently.
* Graph and ontology counts moved: 5 metrics added, 4 ambiguity groups became 1. The Neo4j
  plan is now 1,623 nodes and 3,101 relationships (`tests/data/test_graphdb.py`).

### How to run it
```
python -m samples.load_adventureworks --views-only     # once, on a database built earlier
python -m agentic_reporting.agents.sales_chat.chat --db samples/adventureworks.sqlite "What were sales in Canada last month?"
pytest -q tests/agents/sales_chat/test_spine.py tests/agents/sales_chat/test_spine_real.py
```

</details>
