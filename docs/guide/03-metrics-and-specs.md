# 3. Who decides what "revenue" means?

**In one line:** Each business number is written down once, in a reviewed file, and everyone uses it.

## The idea
Ask three teams for "revenue last month" and you may get three numbers.
An AI makes this worse: it picks a meaning each time.
So we write each definition once, in one file.
A report is a folder of files: one query and one instruction per section.
Every change to these files goes through review.

## Picture

```mermaid
flowchart LR
    R[Code review] --> M["Metrics file (what each number means)"]
    R --> S["Report skill (one query per section)"]
    M --> C[Chatbot]
    M --> P[Reports]
    S --> P
```

## How it works here
- `specs/metrics.yaml` holds each metric: exact SQL, which date counts, other words, an owner.
- "Sales" alone means the company total: internet and reseller together.
- A word with two meanings, like "margin", is listed; the bot asks which one.
- Each report is a skill folder under `skills/`: SQL, prompts and a golden file.
- Report SQL pastes a metric's definition with `{{ metric: total_sales }}`.
- Code checks every report before it runs. Unknown keys and unsafe SQL are errors.

## Try it

```
pytest -q tests/agents/report/test_spec.py
python -m agentic_reporting.agents.report.skills list
```

## Common mistakes
- Letting the model work out "sales" from column names. It changes its mind.
- Putting the sums in a long prompt. Then nobody reviews them like code.
- Changing a report without its golden file. The test and the definition drift apart.

## New words

| Word | Meaning |
|---|---|
| metric (governed metric) | A business number defined once, with an owner, used everywhere. |
| synonym | Another word people use for the same thing. |
| skill (report skill) | A folder under `skills/` holding one report's SQL, prompts and tests. |
| spec (report spec) | A YAML file: per section, one SQL query and one writing instruction. |
| YAML | A simple text format for settings and lists. |
| semantic layer | A company's shared definitions of business numbers. |
| golden file | A list of what a report must contain, used as a test. |
| query | One request to a database for data. |
| read-only | Can look, cannot change. |

<details>
<summary>More detail (open when you need it)</summary>

> Updated 5 Dec 2026: the summary above reflects the current code; the text below is the original record.

### Who decides what "revenue" means?

Ask three teams for "revenue last month" and you may get three numbers. One includes tax.
One subtracts returns. One uses the ship date, not the order date. None is wrong; they just
mean different things. An AI makes this worse: it picks a meaning each time it answers.

The fix is old and boring, and it works: **write the definition down once, and make every
consumer use it.**

### Decision: governed metrics in one reviewed file

**The simple way.** Let the model work out "sales" from the column names.

**What goes wrong.** Monday it sums `SalesAmount`. Tuesday it adds `TaxAmt`. Both answers look
confident. Nobody notices until two reports disagree in a meeting.

**What we do.** `specs/metrics.yaml` defines each business number once:

```yaml
- name: internet_sales
  label: Internet sales (USD)
  table: FactInternetSales
  expression: ROUND(SUM(FactInternetSales.SalesAmount), 2)
  time_column: FactInternetSales.OrderDate
  synonyms: [internet sales, online sales, web sales, ...]
  owner: Digital sales (sample owner)
  description: Sales amount of internet orders, after discounts, before tax and freight.
```

* **expression** is the exact SQL. The chatbot's model is told to copy it, never to rewrite it.
* **time_column** says which date counts (order date, not ship date).
* **synonyms** are the words people actually use. They help the chatbot find the metric.
* **owner** is who to ask about the number. A change is a reviewed pull request; the owner field
  names who should review it, but no code enforces that today (no CODEOWNERS rule).

A change to a definition is a change to this file. It goes through code review like any
other change, and git keeps the history: who changed "revenue", when, and why.

**In an enterprise.** This is called a **semantic layer** or **metrics layer**: dbt Semantic
Layer, Cube, LookML in Looker, or a metrics catalogue. Same idea, more tooling.

**Where.** `specs/metrics.yaml`, loaded by `agentic_reporting/data/schema_graph.py`.

### Decision: a word with two meanings is listed, and the bot asks

A bare "margin" can mean the margin in dollars or the margin as a percent of sales. Both are
governed metrics, so the metrics file says the word is ambiguous:

```yaml
ambiguous:
  - phrases: [margin]
    options: [total_gross_margin, gross_margin_pct]
    ask: Margin in dollars (gross margin) or as a percent of sales?
```

If a question says only "margin", the chatbot asks this question instead of picking one. A
specific phrase like "gross margin percent" never triggers it. Chapter 6 shows it in action.

"Sales" used to be on this list (internet or reseller). Since the two channels were joined into
one `FactSales` view, a bare "sales" means `total_sales`, both channels together, and "internet
sales" or "reseller sales" name one channel.

### Decision: a report is a spec file, not a prompt

**The simple way.** Write a long prompt: "Write the monthly review. Include revenue by region,
the trend, the best product..."

**What goes wrong.** The prompt is not code. Nobody reviews it like code. Each run the model
decides what to compute, so two runs of the "same" report are different computations.

**What we do.** Each report is a YAML **spec** (`specs/sales_mbr.yaml`). It lists sections. Each
section has exactly one read-only SQL query and one short instruction for the writing:

```yaml
- id: revenue_by_region
  heading: Revenue by region
  sql: |
    WITH latest AS (SELECT MAX(substr(order_date, 1, 7)) AS m FROM orders)
    SELECT region, ROUND(SUM(revenue), 2) AS revenue, SUM(units) AS units,
           COUNT(*) AS orders
    FROM orders JOIN latest ON substr(order_date, 1, 7) = latest.m
    GROUP BY region ORDER BY revenue DESC
  prompt: >-
    For the latest month, say which region led on revenue and how the other regions
    compare. Give each region's revenue and units.
  max_words: 110
```

This is **specs as code**: new computation goes in the SQL, never in the prompt. A person
reviews the SQL once. Every run after that computes exactly the same thing.

**Validation.** The spec is checked before anything runs (`agentic_reporting/data/spec.py`):

* every key must be known (a typo like `promt:` is an error, not silently ignored);
* the SQL must be one `SELECT` (or `WITH ... SELECT`), with no `;`, no comments, and none of
  14 forbidden words such as `INSERT`, `DROP`, `ATTACH`, `PRAGMA`.

**Versioning.** The spec's version is the SHA-256 fingerprint of its bytes. It is printed in the
report footer and stored in the audit log. A year later you can prove which exact definition
produced a report.

**In an enterprise.** Specs live in a git repo with pull-request review and owners per spec
(a CODEOWNERS file). The scheduler runs a tagged version, not whatever is on a laptop.

**Where.** `specs/*.yaml`, `agentic_reporting/data/spec.py`.

**Proof.** `tests/agents/report/test_spec.py` (bad keys and unsafe SQL are rejected).

### Decision: the golden set and the spec are one contract

A **golden report** (`eval/datasets/golden/*.json`) lists what each report must contain: the
sections and the facts each one must mention. Chapter 8 explains how it gates every change.
When a spec changes, its golden file changes in the same pull request, so the test and the
definition never drift apart.

</details>

Next: [4. Scheduled reports](04-scheduled-reports.md)
