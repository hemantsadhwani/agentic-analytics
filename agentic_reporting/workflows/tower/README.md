# The Sales Control Tower

Code watches sales against the forecast range. Each real change opens a **case**. Agents explain it,
propose one ticket, and a person decides ([ADR-0053](../../../docs/adr/0053-sales-control-tower.md)).

**State on 29 Dec 2026:** built and tested offline, not deployed yet. No case has run on a real model, so the
seconds and the dollars of a case are not measured.

## Start reading here
1. `records.py`: what a case is, and how it may move.
2. `steps.py`: the function behind each step.
3. `../../api/routes/tower.py`: what the page can ask for.

## The flow
1. `watch.py` compares a closed month with its forecast and gives **sightings**. No model is asked.
2. Each sighting becomes a case, written once (`opening.py`, `store.py`).
3. The first run does `open > investigate > review > propose > rules > wait_for_person`, then **ends**.
4. A person approves, edits or rejects (`../../agents/action/desk.py`).
5. A yes starts the second run: `act`. Opening the ticket closes the case.

What starts a look: a good run of the sales pipeline, or the replay button (`replays.py`).

## The files
| File | What it is |
|---|---|
| `records.py` | The case and its parts: its moves, its owner, which ticket fits |
| `sighting.py` | What the watcher saw, and the title that code makes from it |
| `watch.py` | The watcher: which months and series are outside their range, which source stopped early |
| `opening.py` | One look at a month: a case for each sighting, and a run for each case |
| `steps.py` | The two runs, and the function behind each step |
| `investigate.py` | Asks the investigation team; its answer becomes the case's finding |
| `review.py` | Asks the demand agent over A2A, as `system:tower`, and waits up to three minutes |
| `store.py` | Cases in the state table; a case only goes forward |
| `board.py` | The live board: one row for each step and each specialist, written as the work happens |
| `numbers.py` | One Operations row for each step in which an agent worked |
| `caps.py` | What the replays may cost, and the plain sentence when a cap is reached |
| `replays.py` | One press of the replay button: the next month in turn that has something to find |
| `runs.py` | Starts the runs of the state machine; `start_act_run(case_id)` is the one after a yes |
| `desk.py` | The work behind the replay, warm-up, summary, cases and board routes |
| `caller.py` | Who calls, and which cases they may see and decide |
| `views.py` | What the page gets about cases, boards, approvals and the audit trail |
| `bench.py`, `wiring.py` | What a step works with, and how it is made from the environment |
| `handler.py` | The Lambda function: one call is one step, under the case's own trace |

The state machine is `infra/modules/app/tower.asl.json.tftpl`, with `tower.tf` beside it. The tests and the
eval run that same file.

## Try it
```
python -m pytest tests/workflows/tower
python -m eval.tower_eval --fake        # offline, $0: every replay month, and again with killed steps
```
How to run it on AWS: [the runbook](../../../docs/runbooks/control_tower.md).

## Rules worth knowing
- **A step may run twice.** Its result and its dollars are kept once, in the ledger of the long investigations.
- **Nothing waits inside AWS.** A case waits in the state table, so a lost run loses no decision.
- **A limit is not a failure.** A case that a day's cap or the kill switch stops closes as `stopped_by_limit`.
- **A step that fails after its retries closes the case as `failed`.** One exception: a case with a person's
  yes stays open, and the yes can be sent again after two minutes.
- **An open review does not hold the case.** When a demand planner must still sign, the case says so and goes on.
- **A replay never hard-codes a month.** The months come from the forecast store: June, July and September 2013.
- **Each owner has a turn.** The next press replays the next month. The turn is remembered for one hour, so a
  new sitting starts with June. The warm-up uses up no turn: the press after it replays the same month.

## Who owns what
Five streams build on this frame at the same time. Each edits only its own files, and new files beside them.

| Stream | Owns |
|---|---|
| BE1 | `workflows/tower/` (watch, steps, store, desk, a handler), the state machine and trigger Terraform, the work behind the replay, warm-up, summary, cases and board routes, the demand agent's second scope |
| BE2 | `agents/action/` (propose, rules, act, desk, the tickets MCP server, the built-in and Jira stores), the tickets Terraform, the work behind the decision, dismiss, approvals, audit and outcome routes |
| BE3 | `core/feedback.py` and the feedback export, `core/agent_cards.py`, `core/quality.py`, the release gate, CI |
| FE1 | `ControlRoom.tsx`, `Cases.tsx`, `CasePage.tsx` and their components (the live board, the action panel) |
| FE2 | `Approvals.tsx`, `Agents.tsx`, `Quality.tsx`, the thumbs on answers, the agent filter on Operations |

**Finished, so nobody edits them without asking:** `api/routes/tower.py`, `api/routes/tower_models.py`,
`caller.py`, `views.py`, `core/quality_views.py`, `core/refusals.py`, `web/src/api/tower.ts`.

**A change to a view** needs two commands, or CI fails: `python -m eval.tower_fixtures` and, in `web/`,
`npm run gen`.

**API Gateway has no catch-all.** Each of the 14 routes is named in `infra/modules/app/tower.tf`, without a
JWT authorizer: the service checks the token itself. A test compares both lists.
