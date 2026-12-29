# 59. Where does the code of one agent live?

**Status:** Decided 29 Dec 2026, not built yet. It extends the house standard of [ADR-0039](0039-one-house-standard.md).

**In one line:** One folder for each agent, with its facts, prompts and tests beside its code; dead code goes, and no product file is over 600 lines.

## The problem
83 modules lie side by side in one folder. To change one agent, a newcomer must first find its parts among all the others.
Small helpers are written several times, and thirteen product files are over 600 lines.
Code from tried and dropped ideas still stands next to the code that runs.

## What we chose

```mermaid
flowchart LR
    A[Delete what nothing uses] --> B[Move: one folder for each agent]
    B --> C[Tidy: one home for each helper, split big files]
    A -.-> L[After each step: the same tests, the same numbers]
    B -.-> L
    C -.-> L
```

- **One folder for each agent:** `agent.yaml`, `prompts/`, `evals/` and its code. Beside them `workflows/`, `core/`, `data/` and `api/`.
- **Delete by a rule, not by eye.** No live import, no job or runbook that names it, and its proof stays.
- **One home for each helper,** and no product file over 600 lines.
- **Three kinds of commit, never mixed:** delete, move, change. So a reader can trust that a move changed nothing.
- **A README in every folder** says where to start reading.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Leave the layout, and write a better map | The map is there already. It lists 387 modules and does not say which belong together |
| A repo for each agent | They share the checker, the state and the sign-in. Those would be copied, and copies drift |
| Move first, delete later | Then dead code is moved, reviewed and tested for nothing |
| Rewrite while moving | A review could not tell a move from a change |

## What it cannot do yet
- **Nothing is moved or deleted by this page.** The number of lines removed is reported afterwards, not promised.
- A folder shows where code is. It does not make a hard function easy.

## Try it
Nothing to run yet. The size of today's code is in [the code map](../CODEMAP.md).

## In short
> Each agent has one folder: what it is, its prompts, its tests and its code. I delete first, then move, then tidy, in separate commits, and after each step the numbers must be the same. The aim is that a new engineer opens a folder and can follow it.

## New words
| Word | Meaning |
|---|---|
| module | One Python file |
| import graph | A drawing of which file uses which, made by a tool |
| eval | A test that measures how good the answers are |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**The folders.**

| Folder | Holds |
|---|---|
| `agents/sales_chat/` | chat, SQL writer, question reader, documents, forecast and graph questions |
| `agents/report/`, `agents/investigation/` | the report workflow; the quick and the long investigation |
| `agents/action/`, `agents/improvement/` | new ([ADR-0055](0055-one-action-behind-an-approval.md), [ADR-0058](0058-the-improvement-team.md)) |
| `workflows/tower/` | the watcher, the case steps, the records ([ADR-0053](0053-sales-control-tower.md)) |
| `core/` | models, guards, number checker, tracing, state, sign-in, budgets, prompt loader |
| `data/`, `api/` | warehouse, ontology, documents; routes and service |

`demand_agent/` stays a package of its own, because it is deployed on its own. The folder is `core`, not `platform`, because Python has a module of that name.

**A file is deleted only when all three hold:**
1. No live path imports it, by the import graph.
2. No CI job, workflow, Terraform file or runbook command names it.
3. The decision page and the evidence keep the numbers, and name the last commit that held the code.

**Counted on 29 Dec 2026, on `main`:**
- 387 modules, 80,039 lines and 4,612 functions in the whole repo (`docs/CODEMAP.md`).
- 83 modules directly in `agentic_reporting/`.
- Product files over 600 lines: `chat.py` 1,350, `blocks.py` 1,075, `schema_graph.py` 999, `data/ingest/describe.py` 987, `ontology.py` 912, `forecast_chat.py` 852, `graphdb.py` 808, `service.py` 718, `render_html.py` 701, `demand_agent/taskstore.py` 678, `agents/investigation/agents.py` 635, `agents/investigation/planner.py` 628, `graph.py` 627.
- The same small helper in several files: `_words`, `_iso` and `_now` in 4 each; `new_id`, `_pct`, `_round` and `_month` in 3 each.

**What stays from ADR-0039.** Its limits for new code hold: 400 lines for a module, 50 for a function. The 600 is the new ceiling for the old files. The list of exceptions in `ruff.toml` may only get shorter.

</details>
