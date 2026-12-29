# The spine: one definition of each business word

**In one line:** Each business word has one written definition in git, and code reads it from there.

## The idea
Each business word has one written definition.
It lives in git and changes only through a reviewed change.
Code reads the definition; no prompt repeats it.
The SQL route uses no graph database server; relationship questions go to a Neptune graph
session (ADR-0030).
The definitions are YAML files, Python rules, and one view in the warehouse.

## Picture

```mermaid
flowchart LR
    A["Metrics file (what a number means)"] --> D[Chatbot]
    B["Entities file (which names exist)"] --> D
    C["Time rules (what 'this quarter' means)"] --> D
    A --> E[Reports]
    A --> F[Forecasting]
```

## How it works here
- Metrics live in `specs/metrics.yaml`: one SQL expression, an owner, other words.
- A plain word like "sales" has one default meaning: the company total.
- Names users type, like "Mountain Bikes", are listed in `specs/entities.yaml`.
- `FactSales` is one view that puts both sales channels in one shape.
- Time words become exact dates in `agentic_reporting/agents/sales_chat/timeframe.py`.

## Try it

```
pytest -q tests/agents/sales_chat/test_spine_real.py
python -m agentic_reporting.agents.sales_chat.chat --db samples/adventureworks.sqlite "What was the profit on Mountain Bikes this quarter vs last year?"
```

## New words

| Word | Meaning |
|---|---|
| metric | A governed number, with one SQL expression, an owner and other words for it. |
| dataset (view) | A saved query that puts several tables in one shape (`FactSales`). |
| entity | A column whose values are names users type ("Mountain Bikes"). |
| hierarchy | Which value rolls up into which (product, then subcategory, then category). |
| anchor | The date that "this quarter" counts back from. |
| ontology | A written, shared model of business words and how they relate. |
| YAML | A simple text format for settings and lists. |
| git | A tool that keeps every version of every file, with who changed it. |
| prompt | The text you send to a model. |

<details>
<summary>More detail (open when you need it)</summary>

"The ontology is the spine." Each business word has ONE written definition, kept in git and
changed only by a reviewed diff. Code reads the definition; no prompt restates it.

The SQL route needs no graph database server (ADR-0016); since ADR-0030, relationship questions go to a
Neptune graph session. The definitions are YAML files and Python
rules, plus one view in the warehouse.

Words used here:

* **Metric:** a governed number, with one SQL expression, an owner and synonyms ("profit").
* **Dataset:** a view that puts several tables in one shape (`FactSales`).
* **Entity:** a column whose values are names users type ("Mountain Bikes").
* **Hierarchy:** which value rolls up into which (product → subcategory → category).
* **Anchor:** the date that "this quarter" counts back from.

### What is defined where, and who uses it today

| Definition | Lives in | Chat | Forecasting | Reports |
|---|---|---|---|---|
| Metrics (expression, grain, owner, synonyms, `unit`) | `specs/metrics.yaml` `metrics:` | yes: schema linking picks one; the SQL writer must use its expression | the panel's total units are tested equal to `total_units` (`tests/agents/sales_chat/test_spine_real.py`); the panel SQL does not read the file | yes, through `{{ metric: <name> }}` (ADR-0017). Monthly review: headline (total_sales, gross_margin_pct, total_orders), territories (total_sales), categories and top models (total_sales, gross_margin_pct). Quarterly review: headline, trend, categories, territories. Own arithmetic, on purpose: monthly decisions (rules need unrounded sums per channel), monthly trend and the headline's internet share (per-channel splits), and every "vs prior / vs last year" change (computed from the governed values) |
| Default meaning of a plain word ("sales" = company total) | `specs/metrics.yaml` synonyms (longest phrase wins, words in order) | yes | no | no: a report names its metric |
| Ambiguous words (a bare "margin") | `specs/metrics.yaml` `ambiguous:` | yes: asks back | no | no: a report names its metric |
| Dataset: the `FactSales` view and its declared joins | the view: `samples/load_adventureworks.py`; its joins: `specs/metrics.yaml` `datasets:` | yes: the view is a table in the schema graph; its joins are declared | yes: `forecasting/sql/demand_monthly.sql` reads the view (the joins are written in that SQL) | yes: every query of both report skills reads `FactSales`; joins to dimensions are written in the SQL |
| Complete-through rule (combined data stops at the earliest channel's last date) | `specs/metrics.yaml` `complete_by:`; code in `chat.last_dates` | yes: the anchor, and a plain-words assumption | its own month-level version: `forecasting/panel.py` `last_common_month` (the last month every channel reported) | yes: `skills/_shared/sql/_complete_through.sql`, one SQL block both skills include; then each skill's own `_period.sql` (monthly: the month of that date; quarterly: the latest complete calendar quarter) |
| Entities (which columns hold names) | `specs/entities.yaml` `entities:` | yes: the value index turns names into exact filters | no | no |
| Hierarchies (product → subcategory → category; region → country → group) | `specs/entities.yaml` `broader:`, read from the warehouse's foreign keys | yes: joins along the schema graph; "Mountain Bikes" filters the subcategory | category × territory region, written as joins in the panel SQL | joins written in each section's SQL (product → subcategory → category; territory region) |
| Time rules, one period ("last 10 days", "Q3 2013", "this quarter") | `agentic_reporting/agents/sales_chat/timeframe.py` `resolve` | yes | no (monthly periods in `forecasting/config.py`) | no: each skill's `_period.sql` |
| Time rules, two periods ("vs last year", "and 2012") | `agentic_reporting/agents/sales_chat/timeframe.py` `resolve_two`; arithmetic in `agentic_reporting/agents/sales_chat/compare.py` | yes (ADR-0015) | no | no: each section computes "vs prior" and "vs a year ago" in SQL |

The OWL, SKOS and SHACL files in `ontology/` are generated from the two spec files and checked
in CI (ADR-0007). Nothing on the product path reads them.

### The one test question

"What was the profit on Mountain Bikes this quarter vs last year?"

1. "Profit" → `total_gross_margin` (metrics). Its description says profit means gross margin.
2. "Mountain Bikes" → `DimProductSubcategory.EnglishProductSubcategoryName = 'Mountain Bikes'`
   (entities).
3. `FactSales` → `DimProduct` → `DimProductSubcategory` (declared join, then foreign key).
4. The anchor is 2013-11-29: reseller data stops there (complete-through rule).
5. "This quarter vs last year" → 2013-10-01..2013-11-29 and 2012-10-01..2012-11-29
   (`resolve_two`).
6. The model writes one query. Code swaps the dates, runs the second query, and subtracts.

Picture: [`diagrams/spine.drawio`](diagrams/spine.drawio).

</details>
