# 9. How do we see what happened inside a run?

**Status:** replaced on 16 Dec 2026 by [ADR-0037](0037-observability-opentelemetry-genai-on-cloudwatch.md). This choice was built and tested, but no key was ever set in the cloud, so it never ran there. The page is kept as the record of the first decision.

**In one line:** Every run and every model call is traced with Langfuse, but only when switched on.

## The problem
The audit row says what was published. It does not say how the run went.
Which step was slow? Which model call cost the most? Why was a question refused?
These questions come up every week in operation.
The answer should be a click away, not a re-run.

## What we chose

```mermaid
flowchart LR
    A[Report run or chat question] --> B[One tracing module]
    B --> C{Langfuse keys set?}
    C -- no --> D[Nothing is sent]
    C -- yes --> E["Trace: steps, model calls, tokens, cost"]
    E --> F[Langfuse dashboard]
```

- Every model call passes one point, so every call is traced the same way.
- A report's run and its later approval are two traces in one session.
- Off by default. On only with the package installed and both keys set.
- If Langfuse is down, the run still works. Tracing errors are dropped.
- One switch keeps prompts and answers out of traces. The audit stays the record.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Logs only (CloudWatch) | Flat lines: no tree of steps, no token or cost view |
| LangSmith | Paid, and the data leaves for another company's cloud |
| Plain OpenTelemetry | Every model view built by hand; still possible later |

## What it cannot do yet
- Not yet run against a live Langfuse server.
- The audit row does not link to its trace yet.
- Eval results are not sent to Langfuse yet.

## Try it
```
pip install -e ".[observe]"
make demo        # the run to the gate is one trace; approve it and the second joins the session
```

## In short
> "Every model call goes through one provider wrapper, so tracing has one choke point. It is
> off by default and fails open: a run never fails because Langfuse is down. The dashboard's
> cost is the same number as the audit row's."

## New words
| Word | Meaning |
|---|---|
| trace | The record of one run: its steps, timings and model calls |
| session | Several traces that belong together, like a run and its approval |
| token | A piece of a word; models charge per token |
| Langfuse | Free, open-source software that stores and shows traces |
| fail open | If the helper breaks, the main work carries on |
| choke point | One place everything passes through |
| CloudWatch | AWS's log service |
| LangSmith | A paid tracing service |
| OpenTelemetry | An open standard for sending traces |
| eval | A test run over fixed questions with known answers |
| audit row | The lasting record of what was published and who approved it |
| prompt | The text we send to the model |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**Status:** accepted · 2026-12-05

**Original title:** ADR-0009: Trace every run and every model call with Langfuse, off by default

### Context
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

### Decision
**Langfuse, behind one module (`agentic_reporting/core/tracing.py`), off unless configured.**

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

### Consequences
* Self-hosted Langfuse keeps prompts and data inside our network, and it costs nothing but
  the host. Its stack is heavier than the app: web, worker, Postgres, ClickHouse, Redis and
  S3-compatible storage. On AWS it would run beside the agents on EKS (ADR-0008). Until then,
  it runs locally with Docker.
* Tested offline against the real SDK: `tests/core/test_tracing.py` builds a real `Langfuse`
  client whose spans go to an in-memory OpenTelemetry exporter. CI installs `[observe]` for
  that. **Not yet run against a live Langfuse server**; say so until it has been.
* Next: link the audit row to its trace id; push golden-eval results as Langfuse scores or
  datasets, so quality and cost chart in one place.

### How to run it
```
pip install -e ".[observe]"
# self-hosted (needs Docker): the official compose file
git clone https://github.com/langfuse/langfuse.git && cd langfuse && docker compose up
# open http://localhost:3000 → create a project → copy its keys
export LANGFUSE_BASE_URL=http://localhost:3000
export LANGFUSE_PUBLIC_KEY=pk-lf-...  LANGFUSE_SECRET_KEY=sk-lf-...
make demo        # the run to the gate is one trace; approve it and the second joins the session
```

</details>
