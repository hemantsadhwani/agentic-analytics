# 18. How does the chatbot answer forecast questions safely?

**In one line:** The model picks the tool. Code supplies every value and checks the pick before the call.

## The problem
A user asks "What demand do we expect for Bikes in Germany next quarter?".
Some forecast tool must be chosen and filled in. That is a model's job.
But a model can pick the wrong tool, misspell a category, or drop the place.
Each mistake gives a confident answer to a different question.

## What we chose

```mermaid
flowchart LR
    A[Question] --> B{Forecast words?}
    B -- no --> C[Normal SQL route]
    B -- yes --> D["Code finds category, region and months"]
    D --> E[Model picks a tool and fills it in]
    E --> F{"Code check: right tool, same values, nothing dropped?"}
    F -- yes --> G["Call the tool, check the answer"]
    F -- no --> H["One repair, then refuse"]
```

- Forecast words send a question here: forecast, expected, outlook, next quarter.
- Forecasts exist only per category and region. Other names get a rephrase hint.
- The tool list comes from the server, so a new tool needs no chat change.
- The model may not invent, change or drop a value. Code checks this.
- Numbers about the future must say "forecast", "expected" or "projected", never "will".

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Let the model call tools in a free loop | More calls, more cost, no single place to check values |
| Answer with SQL over the forecast file | Refusals, arithmetic and sources redone in prompts |
| Write the tool list into the chat code | A sixth tool would need a chat change |

## What it cannot do yet
- On a real model the golden set is small: 15 questions, Gemma 3 12B only, on the fixture store (8 Dec 2026: 15/15, twice).
- The routing is a word list. "Expected margin last month" comes here and is refused.
- A named future month, like "January 2014", is refused. Ask "next month" instead.

## Try it
```
python -m eval.forecast_chat_eval          # golden questions over the fixture store, controls
pytest -q tests/agents/sales_chat/test_forecast_chat.py
```

## In short
> "MCP earns its place when a model picks the tool. The model picks the tool and fills its
> slots. But code finds every value first and checks the pick: same values, nothing dropped,
> no invented month. Four broken pickers are refused before any tool is called."

## New words
| Word | Meaning |
|---|---|
| tool | One action on the forecast server, like "get forecast" |
| MCP | Model Context Protocol: a standard way for AI apps to call tools |
| slot | One input of a tool, such as the category or the number of months |
| route | The path a question takes: the SQL path or the forecast path |
| repair | One more try that tells the model what was wrong |
| rephrase hint | A suggested question we can answer, like "Bikes" for "Mountain Bikes" |
| prompt | The text we send to the model |
| SQL | The language for asking a database questions |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

> Updated 5 Dec 2026: the summary above reflects the current code; the text below is the original record.

**Status:** accepted · 2026-12-05

**Original title:** ADR-0018: Forecast questions in the chatbot: the model picks the tool, code checks the pick

### Context
The forecasts sit behind an MCP server: five read-only tools over a store of batch forecasts
(ADR-0012). The monthly report calls one tool with fixed arguments (ADR-0013). A fair
challenge follows: "if the arguments are fixed in a file, why MCP at all?"

MCP earns its place when **a model picks the tool**. A user types "what demand do we expect
for Bikes in Germany next quarter?". Some tool must be chosen and its arguments filled. That
is a model's job. But a model that picks a tool can also pick the wrong one, misspell a
category, drop the territory, or ask for a different month. Each of those gives a confident
answer to a different question.

This is the same problem the SQL route already solved (ADR-0006): the model writes the SQL,
but code resolves the filters and dates first and checks they are in the SQL.

### Decision
**The model chooses the tool and the slots; code supplies and verifies every value.**

A slot is one argument of a tool, such as `category` or `horizon_months`.

The route, in six steps (`agentic_reporting/agents/sales_chat/forecast_chat/`, hooked from `chat/routing.py`):

1. **Is it a forecast question? (code, no model.)** A word list: forecast, predicted,
   projection, projected, expect(ed), outlook, backtest, or "next month / next
   quarter / next N months / next year". The word "demand" alone does not route here:
   "demand for Bikes last month" is about the past and is answered from the warehouse as
   units sold. A forecast-worded question never goes to the SQL
   route, so it is never answered from history. With no forecast store configured, the answer
   is "Forecasts are not set up here" (status `unavailable`, exit 4).
2. **Understand, in code.** The value index finds the names. Forecasts exist by product
   category and sales territory region only. Any other name is refused in plain words (a
   subcategory, a product, a model, a country). If the value hierarchy gives it exactly one
   parent category or region, that is offered as a rephrase ("Mountain Bikes" → "Bikes",
   "Washington" → "Northwest"). The unit is units sold, both channels (the governed metric
   `total_units`). A money word ("sales", "profit") is refused with a "units" rephrase. A
   word nobody understood stops the run, exactly as on the SQL route ("Atlas Laptop" is never
   read as the total). Time words become a horizon ("next quarter" = 3) or months (YYYY-MM),
   counted from the last month the model saw (`trained_through`, read from the store).
3. **The model picks.** One call. The tool list comes from the server (`tools/list` over
   MCP, `forecasting.client.list_tools`). The user turn holds the question and a RESOLVED
   block: the values code found, under the tools' own argument names (`level`, `category`,
   `territory`, `series_id`, `horizon_months`, `period`, `from_period`, `to_period`).
   Code narrows the list first (`offered_tools`): only tools that fit what was named, and,
   since 8 Dec 2026, only the tool the question's intent words ask for ("why" → explain,
   "which series" → the listing, an accuracy word → the backtest report, or forecast vs
   actual for a named series); if that tool cannot fit, it alone is offered and the pick is
   refused, never answered by another tool. With one tool offered the model still picks it,
   so every answer has the same audit line. Live, Gemma had answered "Which series can you
   forecast?" with forecast_vs_actual.
4. **Code checks the pick** (`check_pick`, pure, unit-tested with no MCP and no model):
   * the tool is one the server listed;
   * the arguments validate against that tool's JSON schema, as the server listed it;
   * first, code drops every argument it did not resolve and the tool does not require, and
     records it under `dropped` (8 Dec 2026: live, Gemma filled `territory: "All Regions"` on
     plain questions, repeated it in the repair, and they were refused). Code owns the values; the
     model only picks the tool. Time words code read but did not turn into months ("year over
     year") keep the model's period, so the check still judges it. An inferred `level` (code
     works it out from the names) is dropped for a tool whose `level` defaults to "all
     levels": it picks a series, and a listing or report was asked about everything;
   * every argument value is a resolved value (or the tool's own default). The model may not
     invent a category, change a spelling or pick another horizon; an `as_of` nobody named is
     dropped, never sent;
   * nothing is dropped. A resolved value the tool takes must be passed, unless the tool's
     default is the same value. A named category, territory or period that the chosen tool
     cannot take at all is a failure too: the answer would be about more than was asked.
   One repair turn names what is wrong. A second bad pick is refused, with the reasons.
5. **Call the tool over MCP.** A status other than `ok` (`unknown_series`, `too_short`,
   `out_of_horizon`, ...) becomes a plain refusal. A missing store is `unavailable`.
6. **Answer, checked.** The table goes through `query.table_result`, the same function SQL
   rows use, so its numbers become facts. One row: a template sentence, no model call. More
   rows: the model writes one or two sentences, checked by the number checker and a hedge
   rule for numbers about the future (a `p50` column): use "forecast", "expected" or
   "projected"; never "will". One repair, then template lines. Since 8 Dec 2026 the answer to
   any of the five known tools is written by code from the tool's columns, each number next to
   what its row and column say it is (`tool_sentence`): live Gemma wrote three months as "17180,
   19408, or 22914" and gave a driver's value as the forecast, though every number passed the
   checker. The model writes only for a table the chat does not know. The answer states the unit,
   the model and version, the month it was trained through, that p10 to p90 is an 80% range,
   and the provenance line (`render.forecast_line`). The audit line records the tool, its
   arguments and the store's run id.

Period labels such as `2013-12` are not flagged as made-up numbers: `table_result` already
adds the years of date-like text cells to `dates_ok`, and the checker skips a valid
`YYYY-MM` whose year is there. Column names that hold a digit (`coverage_80_pct`) are passed
to the checker as names, because they come from the tool's contract, not from the model.

**A territory alone** ("demand in Germany next month") has no series of its own: the
hierarchy is total → category → category × territory. The route sends `level:
category_territory` with only the territory, and the tool returns each category in that
territory. The answer says so, and says the p10 and p90 of different categories do not add
up. Series too short to forecast are left out by the tool, with a note.

### Two ways to pick
* **Native tool calling** when the provider has its own `pick_tool`.
  `BedrockConverseProvider` sends every tool as a `toolSpec` with `toolChoice: {"any": {}}`
  and reads the `toolUse` block. The MCP schema is made small first (`input_schema`: no
  titles, `anyOf [X, null]` becomes `X`); optional arguments stay optional, because a
  left-out argument means the tool's default.
* **Structured output** for every other provider, and as the fallback when the model refuses
  tool use or answers in text: the tool list goes into the prompt and the reply is
  validated as `{tool, arguments}` (`providers.base.pick_tool`).

Either way the pick is only a proposal. The check in step 4 is the same.

### What the offline fake proves, and what it does not
`FakeToolPicker` picks by a word table (accuracy → `backtest_report`, why → `explain_forecast`,
"forecast vs actual" → `forecast_vs_actual`, "which series" → `list_series`, else
`get_forecast`) and fills slots only from RESOLVED. It proves the plumbing: discovery over
MCP, the structured path, the pick check, the MCP call, the answer check. It does **not**
prove that a model picks well. The native path has been tested against a stub Bedrock
client. On AWS, the smoke test asks one forecast question of a real model (Gemma) and it
passes (5 Dec 2026); the first try failed and led to `fitting_tools`. On 8 Dec 2026 the 15
golden questions ran on Gemma 3 12B (`bedrock-converse`, ap-south-1) over the fixture store:
7/15 before the drop rule, 12/15 after it (twice), 15/15 after the intent rule (twice), and
15/15 twice more once code wrote the multi-month answers
(`eval/results/forecast_chat_gemma-3-12b_2026-12-08.json`, $0.0011 to $0.0018 a run). The
code-written sentences for the other four tools came later that day and have run offline
only. No other model has been measured.

The negative controls run in every eval: a picker that drops a resolved value, one that
invents a value, one that names an unknown tool, one that sets `as_of`. Each is refused in
every answered golden case it changes, before any tool is called. A fabricating answer
writer never gets its number into the answer.

### Rejected
* **Let the model call tools in a free loop** (an agent that calls tools until it is done).
  More calls, more cost, and no single point where code checks the values. One question
  here needs one tool.
* **Answer forecast questions with SQL over the store.** The store is a file of tables, so a
  model could query it. But then the refusals (too short, out of horizon), the arithmetic and
  the provenance would be re-implemented in prompts. The tools already own them (ADR-0012).
* **Hard-code the tool list in the chat.** Then a sixth server tool would need a chat change.
  The chat reads `tools/list`; a test adds a sixth tool on the server side only and the chat
  lists, picks, checks, calls and answers it.

### Known limits
* Routing is a word list. "Expected margin last month" goes to the forecast route and is
  refused, even though the user may have meant history.
* A named future month ("forecast for January 2014") is refused for `get_forecast`, which
  takes a horizon, not a month. Ask "next month" or "next quarter".
* One tool per question; no multi-step tool use; no follow-up questions yet.
* `level` is the one value code works out rather than reads (from which names were given).
  A tool whose `level` defaults to "all levels" never receives it (dropped, 8 Dec 2026).
* Intent is a word list too ("why", "which series", "accuracy", "vs actual"). A question with
  none of the words offers every tool that fits, and the model chooses.
* The pick message names the RESOLVED keys in the system prompt, so a new tool must reuse
  these argument names to receive resolved values.
* On a real model, 15 golden questions on one model (Gemma 3 12B), fixture store only.

### How to run it
```
pip install -e ".[mcp]"
python -m agentic_reporting.agents.sales_chat.chat --db samples/adventureworks.sqlite \
    --forecast-store forecasting/out/forecast_store.sqlite "What demand do we expect for Bikes next quarter?"
python -m eval.forecast_chat_eval          # golden questions over the fixture store, controls
pytest -q tests/agents/sales_chat/test_forecast_chat.py
```

</details>
