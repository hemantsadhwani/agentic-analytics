---
name: quarterly-business-review
description: Quarterly review of AdventureWorks sales. Headline tiles against the prior quarter and the same quarter last year, the eight-quarter trend, categories, territories and the demand outlook by category.
owner: analytics-team
schedule: quarterly, day 5, 06:00 UTC
audience: sales leadership
---

# Quarterly business review

This file is for people and for the skill catalog. **It never reaches the model.**
Only the files under `prompts/` are sent to the model.

This skill was built with no Python change. It is the test of the skill design: a new
report is a new folder.

## Which quarter

**The report quarter is the latest complete calendar quarter that both sales channels have
data for.** Two steps:

1. *Complete through* (`skills/_shared/sql/_complete_through.sql`, shared with the monthly
   review): each channel has its own last order date, and the combined data is complete only
   up to the earliest of them. Internet data runs to 2014-01-28, reseller data stops on
   2013-11-29, so the data is complete through 2013-11-29.
2. *Complete quarter* (`sql/_period.sql`): take the day after that date, find the start of
   its quarter, and step back one quarter. The day after 2013-11-29 is 2013-11-30, in the
   quarter that starts 2013-10-01, so the report quarter is **Q3 2013** (July to September).
   If the data ran to 2013-09-30, the day after is 2013-10-01 and Q3 2013 is still the
   answer, because Q3 is then complete.

`sql/_period.sql` also lists eight quarters, numbered `k`: 0 is the report quarter, 1 the
quarter before, 4 the same quarter a year ago, and 0 to 7 the eight-quarter trend. Each row
has `start`, `next_start` and a label such as `Q3 2013`.

## The sections

| Section | Rows come from | Governed metrics |
|---|---|---|
| headline | `sql/headline.sql` | total_sales, gross_margin_pct, total_orders |
| trend | `sql/trend.sql` | total_sales, gross_margin_pct |
| categories | `sql/categories.sql` | total_sales, gross_margin_pct |
| territories | `sql/territories.sql` | total_sales |
| demand_outlook | forecast tool `get_forecast`, every category | none (the tool's own numbers) |

Changes in percent (against the prior quarter or last year) are computed in the query from
the governed values. Rankings ("fastest growth") are SQL labels in a `note` column.

## Rules for editing

- `{{ metric: total_sales }}` pastes the definition from `specs/metrics.yaml`. The query
  must read `FactSales` without an alias, because the definition names it in full.
- Every query starts with `WITH {{ include: _complete_through.sql }}, {{ include: _period.sql }},`
  in that order: the period block reads `complete`.
- No SQL comments (`--`); the SQL guard refuses them. Write notes here.
- Never put a number rule in a prompt, and never ask the model to rank.
- After a change: `python -m agentic_reporting.agents.report.skills show quarterly-business-review`,
  `pytest -q tests/agents/report/test_skill_lint.py`, `python -m eval.report_eval --fake`, one line in
  `CHANGELOG.md`.

## Known limits

- The page heading and the tile captions come from three columns of the headline row:
  `period` ("Q3 2013"), `prior_period` and `year_ago_period`. Keep those column names.
- The money rules in `prompts/style.md` are a copy of the monthly review's: a style file
  must sit in the skill's own `prompts/` folder.
