# 4. How do we switch AI models, or run with no internet?

> The two Claude providers below (`anthropic` and `bedrock`) were never used on AWS. The code was removed on 29 Dec 2026; the last
> commit that held it is fbe6688. The one door stays: `fake`, `bedrock-converse` and `ollama`.

> `docker-compose.yml`, named near the end of this page, was removed on 29 Dec 2026; the last commit that held it is d6859a0.
> Private mode stays: `make demo-private` with Ollama on your own machine.

**In one line:** Every model call goes through one door, so changing the model is one setting.

## The problem
Companies differ on where model calls may go.
Some allow a public service. Some allow only their own cloud account.
Some allow nothing outside the building.
The pipeline must not change for each. And "nothing leaves" must be proven, not just said.

## What we chose

```mermaid
flowchart LR
    A[Report pipeline] --> B[One provider door]
    B --> C["Fake writer, free and offline"]
    B --> D["Claude through its maker's service"]
    B --> E[Claude in our cloud account]
    B --> F["Other cloud models, like Gemma, in our account"]
    B --> G[Local model on our own machine]
```

- Five providers; one setting picks one. The recipes, checker, gate and audit do not change.
- Every reply must fit a fixed shape, with one repair try.
- With no key set, the free fake writer is used, and one line says so.
- Private mode is a local model through Ollama.
- Spending limits (dollars and calls) are checked before each call.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Call each model's service straight from the pipeline | Every switch would change the pipeline |
| Just say that private mode sends nothing out | A claim is not proof; a test shows zero connections |

## What it cannot do yet
- A small local model breaks the "numbers only from facts" rule more often. Expect more repairs.
- The private-mode test covers this program only, not the machine's other programs.
- The model benchmark makes real, paid cloud calls, so the offline checks do not run it.

## Try it
```
pytest -q tests/agents/report/test_private_mode.py
make demo-private
```

## In short
> "Every model call goes through one interface. Moving from a public API to our own cloud
> or a local model is one environment variable. For private mode I don't just claim
> it: a test blocks every network connection, runs a full report, and counts zero attempts."

## New words
| Word | Meaning |
|---|---|
| provider | One place a model runs: a public service, our cloud, or our machine |
| API | A way for one program to call another over the network |
| environment variable | A setting read by the program when it starts |
| schema (fixed shape) | The fields a reply must have, checked by code |
| private mode | Running with a local model, so nothing leaves the machine |
| Gemma | A small open model we run in our AWS account |
| benchmark | The same test run on many models, to pick the cheapest one that passes |
| Ollama | A free tool that runs a model on your own computer |
| network connection (socket) | A program opening a line to another computer |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

> Updated 5 Dec 2026: the summary above reflects the current code; the text below is the original record.

**Status:** accepted · 2026-09-30

**Original title:** ADR-0004: One provider interface; private mode runs with no network but the local model

### Context
Enterprises differ on where model calls may go: a public API, their cloud account, or
nowhere outside the building. The pipeline should not change shape across those choices,
and the "nowhere" option has to be demonstrable, not asserted.

### Decision
Every model call goes through one `Provider` protocol (`agentic_reporting/core/providers/`):
`complete(system, messages, max_tokens, schema) -> LLMResponse`, with structured output
validated against a Pydantic schema and one repair round-trip. Implementations:

| `LLM_PROVIDER` | What | Cost |
|---|---|---|
| `fake` | `FactsFakeProvider`: writes prose from the facts in the prompt. Default when no key is set (one stderr line says so). | $0 |
| `anthropic` | Claude via the Anthropic API | list-price estimate |
| `bedrock` | Claude on AWS Bedrock, standard AWS credential chain | list-price estimate |
| `ollama` | A local model via Ollama's HTTP API, stdlib `urllib` only | $0 |

**Private mode** is `LLM_PROVIDER=ollama`. `tests/agents/report/test_private_mode.py` patches
`socket.socket.connect`, `connect_ex` and `socket.create_connection` to raise and record,
stubs only the Ollama HTTP call at the provider boundary, runs a report through pause and
approve, and asserts zero connection attempts. `docker-compose.yml` runs the reporter next
to an `ollama/ollama` container.

Budgets (`--max-usd`, `--max-llm-calls`) are checked before each call; once exhausted, the
remaining sections are "not drafted" and the gate shows it.

### Consequences
* Swapping providers is an env var; specs, checker, gate and audit do not change.
* A small local model follows the "no digits except facts" rule less reliably than Claude,
  so expect more repairs and `[unverified]` marks. The checker makes that visible instead
  of hiding it. This repo does not include a benchmark of model quality.
* The private-mode test proves this process opens no socket other than the stubbed Ollama
  call. It does not prove anything about the machine's other processes or the OS.

</details>
