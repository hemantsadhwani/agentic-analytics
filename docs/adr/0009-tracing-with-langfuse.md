# ADR-0009: Trace every run and every model call with Langfuse, off by default

**Status:** accepted · 2026-12-05

## Context
The audit row (ADR-0003) records *what was published*: spec version, model, cost, numbers
checked, who approved. It does not show *how a run went*: which section took the time, which
model call cost the most, how often the checker sent a section back for repair, or why a
chat question was refused. Those questions come up in operation, and the answer should be a
click away, not a re-run.

Options considered:

* **Logs only (CloudWatch).** Already there for the demo Lambda. Flat lines; no tree of
  run → node → model call, no token or cost view, no sessions.
* **LangSmith.** Good LangGraph support, but a paid product, and the data leaves for a
  third-party cloud unless you pay for self-hosting.
* **Langfuse.** Open source (MIT core), self-hostable with Docker, built on OpenTelemetry.
  Generations carry model, tokens and cost; traces group into sessions; scores chart over time.
* **Raw OpenTelemetry.** The most portable, but every LLM-specific view (cost, prompt,
  generation) would have to be built by hand. Langfuse already speaks OpenTelemetry, so this
  stays open.

## Decision
**Langfuse, behind one module (`agentic_reporting/tracing.py`), off unless configured.**

* **One choke point.** `providers.get_provider()` wraps the provider, so every model call in
  every path (report, chat, eval) is a Langfuse *generation*: model, input/output tokens,
  cache tokens, and the cost the provider already computed. The dashboard's cost is the same
  number as the audit row's.
* **Report runs.** One trace per process step. The run to the gate and the approval after it
  are separate processes, so they are separate traces in one *session*, the thread id.
  A span per graph node; `check` is a `guardrail` span. The gate node is not traced: its
  `interrupt()` ends the step, and the root span records the outcome instead.
  Trace scores: `numbers_checked`, `unverified_numbers`, `outcome`.
* **Chat.** One trace per question: the SQL-writer and answer calls inside it; route,
  status, answer mode, tables and cost on the root; score `answered`.
* **Off by default.** On only when the `langfuse` package is installed (extra `[observe]`)
  and `LANGFUSE_PUBLIC_KEY` + `LANGFUSE_SECRET_KEY` are set. `AR_TRACING=off` forces it off.
  Tests clear the keys, so a developer's keys never send test traces.
* **Fail open.** A tracing error is logged once and dropped. A run never fails because
  Langfuse is down, and an error in traced code is recorded on its span and re-raised
  unchanged.
* **Content switch.** `AR_TRACE_CONTENT=0` keeps prompts, answers and SQL out of traces;
  names, timings, tokens, cost and scores still go. Use it where questions may hold
  sensitive values.
* **Tracing is not the audit.** Traces can be sampled, expire or be deleted. The
  hash-chained audit row stays the record.

## Consequences
* Self-hosted Langfuse keeps prompts and data inside our network, and it costs nothing but
  the host. Its stack is heavier than the app: web, worker, Postgres, ClickHouse, Redis and
  S3-compatible storage. On AWS it would run beside the agents on EKS (ADR-0008). Until then,
  it runs locally with Docker.
* Tested offline against the real SDK: `tests/test_tracing.py` builds a real `Langfuse`
  client whose spans go to an in-memory OpenTelemetry exporter. CI installs `[observe]` for
  that. **Not yet run against a live Langfuse server**; say so until it has been.
* Next: link the audit row to its trace id; push golden-eval results as Langfuse scores or
  datasets, so quality and cost chart in one place.

## How to run it
```
pip install -e ".[observe]"
# self-hosted (needs Docker): the official compose file
git clone https://github.com/langfuse/langfuse.git && cd langfuse && docker compose up
# open http://localhost:3000 → create a project → copy its keys
export LANGFUSE_BASE_URL=http://localhost:3000
export LANGFUSE_PUBLIC_KEY=pk-lf-...  LANGFUSE_SECRET_KEY=sk-lf-...
make demo        # the run to the gate is one trace; approve it and the second joins the session
```
