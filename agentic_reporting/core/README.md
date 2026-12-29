# What the agents share

Models, checks, guards, tracing, state, sign-in, budgets, feedback and versions. Nothing in here knows a sales question or a case,
but for `demand_review/`, the caller's side of the demand agent, and the two page shapes at the end.

Three words used here:
- **Checker:** code that finds every number of a text in the data it came from. Never a model.
- **Owner:** whose record it is: a person (`u:<id>`), a visitor's session, or the organisation. Every stored item has one.
- **Span:** one step of a trace, with its time and cost.

## Start reading here
1. `check.py`: the number checker.
2. `providers/`: how every model call is made.
3. `tracing.py` and `stamps.py`: what is written down about a call.

## The flow of one model call
1. `prompts.py` gives the text and its hash.
2. `budget.py` and `day_budget.py` say whether it may be paid for.
3. `providers/` asks the model; `recorded_replies.py` can read a paid reply back, in evals only.
4. `tracing.py` writes a span with the agent, the prompt's hash and the release (`stamps.py`).
5. `check.py` checks the numbers. A failed check becomes a feedback record (`feedback.py`).

## The files
| File | What it is |
|---|---|
| **Checks and guards** | |
| `check.py` | The number checker |
| `prompt_guard.py` | Code guards against planted orders |
| `guardrail.py` | Amazon Bedrock Guardrails, the second layer |
| **Money and limits** | |
| `budget.py`, `day_budget.py` | The limit of one run, and the one budget of a day |
| `chat_limits.py`, `ratelimit.py` | How much one person may ask, and how often |
| **Who and where** | |
| `identity.py`, `tokens.py`, `names.py` | Who asks, the check of the token, and a first name for the page |
| `store/`, `blobs.py`, `audit.py` | Records, files, and who decided what |
| `secret_store.py`, `switches.py`, `aws_clients.py`, `step_functions.py` | One secret, the switches, the AWS clients, and the one call that starts a state machine |
| **Versions** | |
| `prompts.py`, `agent_manifest.py` | Prompts as files, and the check of an `agent.yaml` |
| `release_record.py` | The record of what one version holds; `--check` compares it with the files |
| `recorded_replies.py`, `recordings.py` | A paid model reply, kept and read back in evals |
| **Watching** | |
| `tracing.py`, `stamps.py`, `trace_export.py`, `trace_view.py` | Spans, what they say about themselves, where they go, and how the page shows them |
| `metrics.py`, `ops.py`, `progress.py` | Counters, the Operations page, live progress |
| `jsonlines.py` | The one way to write a log line |
| **Feedback and quality** | |
| `feedback_record.py`, `feedback.py`, `feedback_export.py` | The one record, how it is kept and counted, and the nightly file |
| `agent_cards.py`, `quality.py`, `quality_views.py` | The Agents page and the Quality page |
| **Small helpers** | |
| `text.py`, `clock.py`, `kept.py`, `refusals.py` | Text, time, a value kept for some seconds, and the ways to say no |
| **Folders** | |
| [`providers/`](providers/README.md) | Every model call |
| [`store/`](store/README.md) | Stored state |
| [`demand_review/`](demand_review/README.md) | Asking the demand agent for a review, over A2A |
