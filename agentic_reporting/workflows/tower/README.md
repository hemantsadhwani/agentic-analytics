# The Sales Control Tower

Code watches sales against the forecast range. Each real change opens a **case**. Agents explain it,
propose one ticket, and a person decides ([ADR-0053](../../../docs/adr/0053-sales-control-tower.md)).

**State on 29 Dec 2026:** the records, the views and the routes are written. The work behind them is
not built yet: each function that says `NotImplementedError("built by stream …")` waits for its stream.

## Start reading here
1. `records.py`: what a case is, and how it may move.
2. `steps.py`: the function behind each step.
3. `../../api/routes/tower.py`: what the page can ask for.

## The flow
1. `watch.py` compares a closed month with its forecast and gives **sightings**.
2. Each sighting becomes a case, written once (`store.py`).
3. The first run does `open > investigate > review > propose > rules > wait_for_person`, then ends.
4. A person approves, edits or rejects (`../../agents/action/desk.py`).
5. A yes starts the second run: `act > close`. The ticket is open, and the case says how it ended.

## The files
| File | What it is |
|---|---|
| `records.py` | The case and its parts: its moves, its owner, which ticket fits |
| `sighting.py` | What the watcher saw, and the title that code makes from it |
| `caller.py` | Who calls, and which cases they may see and decide |
| `views.py` | What the page gets about cases, boards, approvals and the audit trail |
| `desk.py` | The work behind the replay, warm-up, summary, cases and board routes |
| `watch.py` | The watcher: code, no model |
| `steps.py` | The two runs, and the function behind each step |
| `store.py` | Cases in the state table |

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

**API Gateway knows no `/api/tower` path yet.** It has no catch-all, so each of the 14 routes must be
named in Terraform, without a JWT authorizer: the service checks the token itself. BE1 adds all 14.
