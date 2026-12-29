# 13. How are forecast numbers in a report checked?

**In one line:** A forecast table becomes facts, and the same checker checks them as it checks SQL numbers.

## The problem
A report promises that every number came from the data.
A forecast is not in the database, so there is no query to run.
We must turn forecast numbers into facts the checker can check.
We must also handle "no forecast", and show which forecast run was used.

## What we chose

```mermaid
flowchart LR
    A[Report recipe names one forecast tool] --> B[Code calls the tool]
    B --> C{Tool answered ok?}
    C -- no --> D["Section says forecast unavailable, the rest goes on"]
    C -- yes --> E[Table rows become facts]
    E --> F["Model writes, the same checker checks"]
    F --> G[Section names its forecast run]
```

- A section has either a query or a forecast tool call, never both.
- The tool name and its inputs are checked when the recipe loads.
- The checker is unchanged. There is no special case for forecasts.
- A missing forecast stops one section, not the whole report.
- A shaded band in the chart shows the forecast range.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Put the forecast file's SQL in the recipe | Skips the tools, their refusals and their arithmetic |
| Let the model call the tool itself | The model would pick inputs; the checker would have to trust it |

## What it cannot do yet
- The audit row does not say which forecast run a report used.
- Nothing checks that forecast sentences avoid "will" or "guaranteed".
- The report cannot pass its own month yet, so an old forecast file is not flagged.

## Try it
```
make forecast                                   # writes forecasting/out/forecast_store.sqlite
pytest -q tests/agents/report/test_forecast_report.py
```

## In short
> "A forecast section names an MCP tool call in the spec. Code makes the call, and the table
> goes through the same function as SQL rows, so a forecast number becomes a fact. A made-up
> forecast number is caught by the same checker. A missing forecast leaves one section
> unavailable, not the whole report."

## New words
| Word | Meaning |
|---|---|
| fact | One number from a table, with a name like `p50[0]` |
| checker | The program that matches every written number to a fact |
| recipe (spec) | The file that lists a report's sections |
| forecast tool | One action on the forecast server (MCP), like "get forecast" |
| MCP | Model Context Protocol: a standard way for AI apps to call tools |
| forecast range (band) | A low and a high number the real value should fall between |
| audit row | The lasting record of each publish decision |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**Status:** accepted · 2026-12-05

**Original title:** ADR-0013: Forecast numbers reach a report through the same checker as SQL numbers

### Context
ADR-0012 put batch forecasts behind five read-only MCP tools. A report section now needs
to use one: "units for the next three months, with a range, against the same month last year".

The report's promise is that every number in the prose came from the data (ADR-0001,
ADR-0002). A forecast is not in the warehouse, so there is no SQL to run. Three questions
follow: how does a forecast number become something the checker can check, what happens
when there is no forecast, and how does a reader know which forecast run they are reading?

Options considered:

* **Write the forecast store's SQL in the spec.** It works today, but it skips the tools,
  their refusals and their arithmetic (change vs last year). Two copies of the rules. Rejected.
* **Let the model call the tool itself.** The model would choose the arguments, and the
  checker would have to trust what came back through the model. Rejected.
* **The spec names the tool call; code makes it; its table becomes facts.** Chosen.

### Decision
**A section has exactly one of `sql` or `source`.** `source` is
`{tool: forecast.<tool_name>, args: {...}}` (`agentic_reporting/data/spec.py`). The tool name
must be one of `forecasting.contracts.TOOLS`, and `args` must pass that tool's input model.
Both are checked when the spec loads, with the section id in the error, so a typo fails
before any run. `forecasting` is imported only when a spec has a source, so a SQL-only spec
loads on an install without it (a test blocks the import and proves this).

* **Tool rows become facts.** A new graph node, `fetch`, runs after `query_all`. For each
  section with a source it calls `forecasting.client.call_tool` (in-process MCP). The table
  goes through `query.table_result`, the same function SQL rows go through, so a forecast
  number becomes a fact `p50[0]` exactly as a query number becomes `revenue[0]`. Period
  strings such as `2014-01` add their years to the allowed dates, as SQL month columns do.
* **The checker is unchanged.** No tolerance change, no special case. A made-up forecast
  number is rejected, repaired once, and else published as `[unverified]`; the golden eval
  proves it (`eval/datasets/golden/forecast_outlook.json`).
* **Refusals do not stop a report.** If the tool returns a status other than `ok`, or the
  client raises `RuntimeError` (for example no store file), or the MCP client is not
  installed, that one section is not drafted. It renders as
  "Not drafted: forecast unavailable (<reason>)", no model call is made for it, the reviewer
  sees it at the gate, and every other section goes on to draft, check, gate and publish.
  A `ValueError` (a spec mistake the load check missed) still stops the run: it is a bug.
* **Provenance per section.** The tool's `meta` is kept in state (`forecast_meta`). Under the
  section, in Markdown and HTML, one line names it:
  `Forecast run 52f0b025 · model ses v3 · trained through 2013-11 · data f0d5b852c7f0`,
  plus the tool's note if it has one. The report footer is unchanged.
* **A band chart.** `chart: {type: band, band: [p10, p90]}` draws the range as a shaded area
  behind the first line, named in the legend (`band_label`, default "80% range").

Where the store is: `--forecast-store`, else `FORECAST_STORE`, else the client's default
`forecasting/out/forecast_store.sqlite`.

### Consequences
* A forecast section costs one in-process MCP call and no extra model call.
* The monthly report (then `specs/aw_monthly.yaml`; since ADR-0017 the report skill
  `skills/monthly-business-review/`) now has a demand outlook section. Without a
  pipeline run it still publishes, with that section marked unavailable.
* The checker's attribution hint (a warning, never a failure) does not see `p50` as naming
  the column `p50`, because it reads only letters from a sentence. Forecast sections show
  these warnings at the gate until the hint learns digit-bearing column names.

### Deferred
* **Forecast provenance in the audit table.** The audit row records the spec, model and
  counts, not which forecast run a report used. That needs new audit columns.
* **A hedge-word check for forecast prose.** The prompt asks for "is expected to", never
  "will" or "guaranteed", but nothing checks it. A deterministic word check, like the number
  checker, would.
* **Passing the report month as `as_of`.** `get_forecast` already answers `stale` when the
  store is older than the month asked for. The spec cannot pass the report month yet, so a
  report can read a store older than its data without being told.

### How to run it
```
make forecast                                   # writes forecasting/out/forecast_store.sqlite
python -m agentic_reporting.agents.report.run --skill monthly-business-review --provider fake \
    [--forecast-store forecasting/out/forecast_store.sqlite]
python -m eval.report_eval --fake               # includes the forecast_outlook golden
pytest -q tests/agents/report/test_forecast_report.py
```

</details>
