# Long investigations

The same team as one folder up, as a job on AWS Step Functions. It goes on for more rounds, and a stopped worker loses nothing
that was kept ([ADR-0049](../../../../docs/adr/0049-long-investigations-and-past-cases.md)). On in dev, off on prod.

## Start reading here
1. `steps.py`: what every step asks first, and which one runs.
2. `rounds.py`: the steps of one round: start, choose, test, check, save.
3. `ledger.py`: how a step's result and its dollars are kept once. The control tower uses it too.

## The flow
1. `desk.py` starts a job for a signed-in person. `states.py` makes the one call to Step Functions.
2. `data.py` copies the data, so new sales in the middle change nothing.
3. Each step is one short call of `handler.py`. It asks again who may read the data (`access.py`).
4. `choose.py` picks the next look; `judge.py` says when the goal is reached. Both in code first.
5. `answer.py` writes the answer. `cases.py` keeps where the change sat, for the next question.

## The files
| File | What it is |
|---|---|
| `steps.py`, `step.py` | All steps, and one step at work |
| `rounds.py`, `answer.py` | The steps of a round, and the steps after the last one |
| `choose.py`, `judge.py` | What to look at next, and whether anything is new |
| `ledger.py` | Each result once, each dollar once |
| `records.py` | What is stored about a job, and who may write it |
| `access.py` | Who may read the data now |
| `data.py` | The job's own copy of the data |
| `cases.py`, `forget.py` | Past cases, and how a person deletes their own |
| `desk.py`, `views.py` | What the API may ask, and what the page gets |
| `question.py` | Reads a "why" question by code, as the chat does |
| `rules.py` | The limits of one job, from `skills/investigate-a-change/long.yaml` |
| `codec.py` | Tasks and results as JSON, from one step to the next |
| `bench.py`, `wiring.py` | What a step works with, and how it is made from the environment |
| `states.py` | The one call to Step Functions |
| `handler.py` | The Lambda function |

How to run it: [the runbook](../../../../docs/runbooks/long_investigations.md). Offline test: `python -m eval.long_investigation_eval --fake`.
