# 12. How do the report and the chatbot get forecasts?

**In one line:** Forecasts are computed once in batch, then read through a small read-only server.

## The problem
A report section may need a demand forecast.
Training takes minutes and needs heavy libraries. A report takes seconds.
The report, the chatbot and desktop AI apps all need the same numbers.
Each must not keep its own copy of the rules.

## What we chose

```mermaid
flowchart LR
    A["Pipeline: train, test, pick"] --> B[One forecast file]
    B --> C[Small read-only server with 5 tools]
    C --> D[Report]
    C --> E[Chatbot]
    C --> F[Desktop AI app]
```

- The pipeline writes the forecast file once per data release. Nothing trains at question time.
- The server has five tools. Every caller uses the same tools and the same rules.
- Each answer is a table, plus where it came from: run, model, data month.
- A bad request gets a clear reason, never a guess. For example "too short" or "stale".
- The tools do the arithmetic, so the model only copies numbers.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Forecast on request | Slow, heavy, and two runs could give two numbers for one month |
| Batch, then import a Python function | Only Python code in this repo could use it |

## What it cannot do yet
- A cloud-function version with AWS sign-in (IAM) is written and tested, not deployed.
- The local web version has no sign-in. By default it listens on this machine only.
- Forecasts are only as fresh as the last pipeline run.

## Try it
```
python -m forecasting.mcp_server --store forecasting/out/forecast_store.sqlite            # stdio
python -c "from forecasting.client import call_tool; print(call_tool('list_series', {}))"
```

## In short
> "Training happens in batch; serving only reads a SQLite file. Five MCP tools are the one
> contract. The report, the chatbot and any desktop client get the same numbers and the
> same refusals. The tools do the arithmetic, so the checker can check every number."

## New words
| Word | Meaning |
|---|---|
| batch | Work done ahead of time, all at once, not per request |
| data release | A new month of data arriving |
| MCP | Model Context Protocol: a standard way for AI apps to call tools |
| tool | One named action the server offers, like "get forecast" |
| server | A program that waits for requests and answers them |
| stale | Older than the data the caller expects |
| SQLite | A database kept in one file |
| AWS Lambda | A cloud function that runs only when called |
| IAM | AWS's system for who may call what |
| stdio | Talking through a program's input and output, with no network |
| checker | The program that matches every written number to a fact |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

> Updated 5 Dec 2026: the summary above reflects the current code; the text below is the original record.

**Status:** accepted · 2026-12-05

**Original title:** ADR-0012: Compute forecasts in batch, read them over MCP

### Context
A report section may ask for a demand forecast: "units next quarter, by category, against
last year". The forecast must be as trustworthy as a SQL fact. The number checker (ADR-0002)
must be able to check every forecast number the model writes. The same forecasts will later
be asked for by the chatbot (ADR-0006) and by people using a desktop MCP client.

Training and backtesting take minutes and need pandas, LightGBM and friends. A report run
takes seconds and should not carry those libraries.

Options considered:

* **Forecast on request.** Fit a model when a report asks. Slow, heavy, and two runs could
  give two different numbers for the same month. Rejected.
* **Batch, then import a Python function.** Simple, but only Python code in this repo can
  use it. The chatbot or a desktop client would each need their own copy of the rules.
* **Batch, then serve over MCP.** One read-only server; every caller speaks the same protocol.

### Decision
**The pipeline computes forecasts in batch and writes one SQLite file, the forecast store
(`forecasting/store.py`; the pipeline has its own ADRs). A small MCP server only reads that file.**

* **Batch, then read.** The pipeline trains, backtests, gates and writes the store once per
  data release. At serving time nothing is trained. The same question gives the same answer
  until the next store is written. The server imports no pandas and no ML library; it reads
  SQLite with the standard library (a test checks this).
* **One contract over MCP.** Five tools: `list_series`, `get_forecast`, `forecast_vs_actual`,
  `explain_forecast`, `backtest_report` (`forecasting/mcp_server.py`). Each tool's input
  schema is its Pydantic model from `forecasting/contracts.py`, and its output schema is
  `ToolResult`. The report graph, the chatbot later and any desktop MCP client all use the
  same tools. Nobody re-implements the rules. A report fixes its tool and arguments in the
  spec; in the chatbot a model picks the tool and its arguments, and code checks the pick
  before the call (ADR-0018).
* **Every answer is a table with provenance.** A tool returns `status`, `columns`, `rows`
  and `meta`. `meta` names the run, model, data hash and data month. A table goes through the
  same number checker as SQL rows. The tools do the arithmetic (change vs last year, error,
  percent error), so the model only copies numbers.
* **Typed refusals, never guesses.** A bad business request returns a status with no rows:
  `unknown_series`, `too_short`, `stale`, `out_of_horizon`, `no_data`. The model can say
  "no forecast for that" instead of inventing one. Programming mistakes are different: an
  unknown tool or bad arguments is an error, and the client raises `ValueError`.
* **Read-only, three ways.** The store is opened with `mode=ro` and `query_only`; each call
  opens it, runs one pure function (`forecasting/tools.py`) and closes it.

### Two transports
* **stdio** (default): `python -m forecasting.mcp_server --store <file>`. A desktop MCP
  client or a local tool starts it as a child process. Nothing but protocol goes to stdout.
* **Streamable HTTP**, stateless, JSON responses: `--transport http --port 8765`, served at
  `/mcp`. No session is kept between requests, so any copy of the server can answer. This is
  the shape that can later run on AWS Lambda.

The report graph calls `forecasting.client.call_tool(...)`, a sync helper. In tests and CI it
uses an in-process MCP client session on `build_server(store)`: the real server handlers and
result shapes, no subprocess. It can also use `stdio`, or `http` with `FORECAST_MCP_URL`.

### Consequences
* Forecasts are only as fresh as the last pipeline run. `meta.as_of` says how fresh, and a
  caller that expects newer data gets `stale`.
* A new forecast question means a new tool or a new column in `contracts.py`, then a
  release. That is slower than free SQL, and it is the point: the contract is reviewed.
* Tested offline: `tests/forecasting/test_forecast_tools.py` (golden tables and every refusal) and
  `tests/forecasting/test_forecast_mcp.py` (in-process MCP session, plus a real stdio and a real HTTP
  server as subprocesses) against a fixture store with literal numbers
  (`tests/forecast_fixtures.py`).

### Not built yet
* **The HTTP deployment on AWS Lambda.** The HTTP transport runs locally with uvicorn; no
  Lambda handler, no infrastructure, never deployed.
* **Authentication.** The HTTP server has none. Run it on localhost only until it does
  (for example IAM auth on a Lambda function URL, or OAuth through the SDK's auth settings).
* The report graph calls the client from its `fetch` node; see ADR-0013.

### How to run it
```
pip install -e ".[mcp]"
python -m forecasting.mcp_server --store forecasting/out/forecast_store.sqlite            # stdio
python -m forecasting.mcp_server --store forecasting/out/forecast_store.sqlite --transport http
python -c "from forecasting.client import call_tool; print(call_tool('list_series', {}))"
```

</details>
