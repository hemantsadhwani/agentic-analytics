---
name: monthly-business-review
description: Monthly review of AdventureWorks sales in two minutes. Headline tiles, what needs a decision, the 13-month trend, territories, categories, top models and the demand outlook by category.
owner: analytics-team
schedule: monthly, 2nd day, 06:00 UTC
audience: sales leadership
---

# Monthly business review

This file is for people and for the skill catalog. **It never reaches the model.**
Only the files under `prompts/` are sent to the model.

## What the report is

One page about the latest month that both sales channels have data for. Internet sales
run on to Jan 2014, reseller sales stop in Nov 2013, so the report month is Nov 2013 and
the two channels are always compared fairly. Seven sections:

| Section | Rows come from | What it shows |
|---|---|---|
| headline | `sql/headline.sql` | four tiles: sales, margin, orders, internet share |
| decisions | `sql/decisions.sql` | items a rule flagged (the rules are SQL) |
| trend | `sql/trend.sql` | 13 months by channel |
| territories | `sql/territories.sql` | each territory against the same month last year |
| categories | `sql/categories.sql` | sales and margin by product category |
| top_models | `sql/top_models.sql` | the five best-selling product models |
| demand_outlook | forecast tool `get_forecast`, every category | units by product category for the next three months, with a range (a table, no chart) |

## The files

- `report.yaml`: title, data source, and the list of sections. Each section names its
  SQL file and its prompt file.
- `skills/_shared/sql/_complete_through.sql` (shared with the quarterly review): the date
  the combined data is complete through, the earliest of the two channels' last order dates
  (2013-11-29).
- `sql/_period.sql`: the report month (`p.m`, the month of that date), the month before
  (`per.prev_m`) and the same month a year ago (`per.year_m`). Every query starts with
  `WITH {{ include: _complete_through.sql }}, {{ include: _period.sql }},` in that order,
  and the loader pastes both in. A file whose name starts with `_` is only included, never
  run on its own.
- Governed metrics: `{{ metric: total_sales }}` pastes the definition from
  `specs/metrics.yaml`, so this report and the chatbot share one definition. The query must
  read `FactSales` without an alias. Used in headline (total_sales, gross_margin_pct,
  total_orders), territories (total_sales), categories and top_models (total_sales,
  gross_margin_pct). Not used, on purpose: decisions (the rules need unrounded sums per
  channel and category), trend and the headline's internet share (splits by channel).
- `prompts/style.md`: the rules every section shares (how to write money, how to name a
  month). The loader adds it after each section's own prompt.
- `checks.yaml`: extra rules the check step enforces, after the number checker.
- `golden.json`: what the golden eval expects (sections present, facts cited).
- `CHANGELOG.md`: one line per change.

## How to change it safely

1. Change one file. Run `python -m agentic_reporting.agents.report.skills show monthly-business-review`
   to see the resolved sections and the new version.
2. Run `pytest -q tests/agents/report/test_skill_lint.py tests/agents/report/test_skills.py` and
   `python -m eval.report_eval --fake`.
3. Add one line to `CHANGELOG.md`.

The version is a hash of every file in this folder, so any change gives a new version.
It is printed in the report footer and stored in the audit row.

## Never do this

- Never put a number rule in a prompt. A rule ("sales fell more than 10%") is SQL.
- Never ask the model to rank or compare. Rankings are SQL labels in a `note` column.
- No SQL comments (`--` or `/* */`). The SQL guard refuses them. Write notes here instead.
- No Python in a skill. A skill is data only.
- Do not try to loosen the number checker from `checks.yaml`. There is no key for it,
  and an unknown key fails the load.
