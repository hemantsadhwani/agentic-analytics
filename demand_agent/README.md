# The demand agent

A second agent that owns forecasting. It is deployed on its own, with its own data, its own rules and its own person who signs. The sales side reaches
it over **A2A**, the open protocol for giving another agent a job
([ADR-0036](../docs/adr/0036-demand-planning-agent-over-a2a.md)). It does one thing: review one forecast for one month.

Live on prod since 16 Dec 2026. The request from the control tower, without a person, is on dev since 29 Dec 2026, not on prod.

## Start reading here
1. `worker.py`: one review, from the agent's own data to a verdict.
2. `rules.py` and `verdict.py`: the numbers and the rule that decide. Code, never a model.
3. `door.py`: who may ask and who may sign.

## The flow
1. A request comes in at `lambda_front.py`. `door.py` checks the tokens before anything else sees it.
2. `executor.py` writes the job once (`taskstore/`), starts the worker, and answers at once.
3. `worker.py` checks the request against its own data, and tests every model on that series again (`retest.py`).
4. `verdict.py` says keep, watch, or raise at the next model review. `note.py` lets a model write three sentences, and code checks them.
5. "Keep" and "watch" end by themselves. "Raise" waits for a demand planner, who is never the asker.

## The files
| File | What it is |
|---|---|
| `lambda_front.py` | The front door as a Lambda function |
| `app.py` | The A2A app, with the protocol's own library |
| `card.py` | The agent card: a public page that says what the agent offers and which sign-in it needs |
| `door.py` | Every sign-in rule |
| `executor.py` | Opens a review, or takes a signature |
| [`taskstore/`](taskstore/README.md) | The table of jobs. A job only goes forward |
| `worker.py` | One review |
| `retest.py` | The models tested again, spread over the processors |
| `rules.py`, `verdict.py` | The fixed numbers, and the verdict |
| `note.py` | The three sentences, and their check |
| `contracts.py` | The typed parts that cross the border. A change is a new version |
| `parts.py` | Those parts in and out of A2A messages |
| `config.py`, `events.py` | The settings, and one log line for each step |
| `devkeys.py`, `__main__.py` | Local sign-in, and the agent on your own computer |
| `conformance.py` | The same app for the official A2A test kit |
| `prompts/note.md`, `evals/gate.json`, `agent.yaml` | Its one prompt, its gate questions, its page of facts |

## Rules
- It imports only `forecasting` and six modules of `agentic_reporting/core/`: `tokens`, `identity`, `providers`, `tracing`, `jsonlines` and `prompts`. The sales side imports nothing from here. A test holds both.
- Offline test of all its rules: `python -m eval.demand_agent_eval --fake`.
- How to run it: [the runbook](../docs/runbooks/demand_agent.md).
