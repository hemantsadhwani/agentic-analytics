# 10. What exactly do we forecast, and from which data?

**In one line:** Monthly units sold, per product category and sales region, from both channels, read-only.

## The problem
Reports say what happened. Managers also ask what comes next.
A forecast must know what one series is, and which months count.
It must read the data with no way to change it.

## What we chose

```mermaid
flowchart LR
    A[Online and shop sales] --> B[Read-only query adds both channels]
    B --> C[Monthly units per category and region]
    C --> D["Data checks: stop if any fails"]
    D --> E{24 months of history?}
    E -- yes --> F[A model may forecast it]
    E -- no --> G["Simple 3-month average, flagged"]
```

- One series is one category in one region: 40 series in all.
- We forecast only these bottom series and add them up, so every total matches.
- Months run from 2011-01 to the last month both channels report: 35 months.
- After a series' first sale, a month with no sales counts as 0.
- Checks run before any model. A fingerprint ties each result to its data.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Revenue instead of units | Price changes and discounts would mix two questions |
| One series per channel | The shop channel has months with no orders; mostly gaps |
| Country instead of region | The US has five regions with very different volumes |

## What it cannot do yet
- 6 series have only 12 months, so they get the simple average.
- 6 more series are never scored at the bottom level in testing.
- Revenue, price, promotion and channel share are not modelled.

## Try it
```
python -m forecasting.pipeline --db samples/adventureworks.sqlite --out forecasting/out
pytest -q tests/forecasting/test_forecasting_panel.py
```

## In short
> "I forecast monthly units at category by region: 40 series, both channels summed. Forecasts
> are made only at the bottom and added up, so every level adds up exactly. A series needs 24
> months of history; the 6 short ones get a flagged three-month average."

## New words
| Word | Meaning |
|---|---|
| forecast | A best guess of future numbers, from past numbers |
| series | One line of monthly numbers, such as Bikes in the Northwest |
| channel | A way we sell: online, or through bike shops (resellers) |
| category, region | A product group (Bikes), and a sales area (Northwest) |
| read-only | Allowed to read, never to change |
| fingerprint (hash) | A short code computed from the data; new data gives a new code |
| fallback | The simple rule used when a series is too short |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**Status:** accepted · 2026-12-05

**Original title:** ADR-0010: Forecast monthly units at category × territory, from both channels, through the read-only path

### Context
The reporting product answers "what happened". Managers also ask "what next": how many units
of Bikes will the Northwest sell next quarter? A forecast needs a grain (what is one series),
a window (which months), and a source it reads without being able to damage it.

The data is the AdventureWorks DW sample: two fact tables, `FactInternetSales` and
`FactResellerSales`, with `OrderQuantity` per order line and `OrderDate` as text.
What the data looks like (checked 2026-12-05):

* December 2010 holds three days of orders (29-31 Dec) in both channels.
* The reseller channel ends in November 2013; the internet channel runs to January 2014
  (January 2014 is partial). The last month both channels report is **2013-11**.
* The reseller channel has no orders at all in February, April and June 2011.
* Internet sales of accessories and clothing start in December 2012; internet units grow
  about tenfold through 2013. Australia and Germany sell accessories, clothing and components
  only from December 2012.
* 209 products have no subcategory (so no category), but none of them was ever sold.

### Decision
**Grain.** Monthly units (`OrderQuantity`), the two channels summed, at three levels:
`total` → `category` (4) → `category × SalesTerritoryRegion` (40). The bottom id is
`"<category>|<territory>"` (`contracts.series_id`). Forecasts are made only at the bottom
and summed up (`hierarchy.py`), so every level adds up exactly.

* *Units, not revenue*: price changes and discounts would mix two questions into one number.
* *Channels summed*: we forecast demand; channel mix is a separate question, and the reseller
  channel's missing months would make a reseller-only series mostly gaps.
* *Region, not country*: the United States splits into five regions with very different
  volumes; country would hide that.

**Window.** From `config.FIRST_MONTH = "2011-01"` (the three-day December 2010 would look like
a collapse) to the last month present in BOTH channels (a month only one channel has reported
is not finished). `--as-of YYYY-MM` caps it earlier; it is the future "data release clock".
A later `as_of` than the data is refused.

**Zero-fill.** Each series runs from its own first sale to the last month; a month with no
sale is 0 units. Before its first sale a series does not exist (it is not 0).

**Read path.** One SQL file (`forecasting/sql/demand_monthly.sql`) runs through the product's
`run_query`: `validate_sql` (one SELECT, no comments), a read-only SQLite URI and
`PRAGMA query_only`. The pipeline cannot write to the warehouse.

**History rule.** A series needs `MIN_HISTORY = 24` months before a model may forecast it
(two full seasons). Shorter series get a flagged 3-month mean (`fallback_mean3`).

**Checks before any model** (`checks.py`, the pipeline stops if one fails): expected columns;
no negative units; no missing month inside any series; the panel total equals an independent
`SUM(OrderQuantity)` over both facts for the same months; every sold unit joins to a category
and a territory; every series ends on the expected last month.

**Fingerprint.** `data_hash` = sha256 of the sorted bottom panel as text. It goes into the
store's `runs` row, the MLflow run and the model card, so a result can be traced to its data.

### Consequences
* 35 months (2011-01 … 2013-11), 40 bottom series: 34 `ok`, 6 `too_short` (accessories,
  clothing and components in Australia and Germany, 12 months each).
* 6 more series (France and United Kingdom × accessories, clothing, components) start in
  December 2011: they are `ok` in production (exactly 24 months) but too short at every
  backtest origin, so they are never scored at the bottom level (28 of 40 series are).
  Their production forecasts are the champion's, unscored.
* The 2013 step change is in the data, not a bug; it is the main reason simple models are hard
  to beat here (ADR-0011).
* Revenue, price, promotion and channel-share features are out of scope.

</details>
