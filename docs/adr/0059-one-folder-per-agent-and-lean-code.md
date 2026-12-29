# 59. Where does the code of one agent live?

**Status:** Decided and done 29 Dec 2026, with the [control tower](../plans/2026-12-29-sales-control-tower.md). On dev and live on prod since 29 Dec 2026. No product file is over 600 lines any more. It extends the house standard of [ADR-0039](0039-one-house-standard.md).

**In one line:** One folder for each agent, with its facts, prompts and tests beside its code; dead code goes, and the ceiling for a product file is 600 lines.

## The problem
83 modules lay side by side in one folder. To change one agent, a newcomer had to find its parts among all the others.
Small helpers were written several times, and thirteen product files were over 600 lines.
Code from tried and dropped ideas still stood next to the code that runs.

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
| Leave the layout, and write a better map | The map was there already. It listed 387 modules and did not say which belong together |
| A repo for each agent | They share the checker, the state and the sign-in. Those would be copied, and copies drift |
| Move first, delete later | Then dead code is moved, reviewed and tested for nothing |
| Rewrite while moving | A review could not tell a move from a change |

## What it cannot do yet
- **The product did not get smaller.** It had 55,804 lines of Python before the build and has about 60,000 after it (exact counts below). Old code went, and the control tower came in the same days: its three new folders hold 5,098 lines.
- Thirteen product files are still over 400 lines, the limit for new code. The longest is `api/web_api.py`, with 568.
- One old function stays: `aref-<env>-chat`. Its removal deletes AWS resources, so a person must run that plan by hand.
- A folder shows where code is. It does not make a hard function easy.

## Try it
```
git ls-files 'agentic_reporting/*.py' 'demand_agent/*.py' | xargs wc -l | sort -n | tail     # the longest product files
make lint                                       # fails when a file or a function over its limit grows
```
The size of every module today: [the code map](../CODEMAP.md).

## In short
> Each agent has one folder: what it is, its prompts, its tests and its code. I delete first, then move, then tidy, in separate commits, and after each step the numbers must be the same. The aim is that a new engineer opens a folder and can follow it. [Start here](../guide/start_here.md) follows one case through all of them.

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
| `agents/action/`, `agents/improvement/` | new with the tower ([ADR-0055](0055-one-action-behind-an-approval.md), [ADR-0058](0058-the-improvement-team.md)) |
| `workflows/tower/` | the watcher, the case steps, the records ([ADR-0053](0053-sales-control-tower.md)) |
| `core/` | models, guards, number checker, tracing, state, sign-in, budgets, prompt loader |
| `data/`, `api/` | warehouse, ontology, documents; routes and service |

`demand_agent/` stays a package of its own, because it is deployed on its own. The folder is `core`, not `platform`, because Python has a module of that name.

**A file is deleted only when all three hold:**
1. No live path imports it, by the import graph.
2. No CI job, workflow, Terraform file or runbook command names it.
3. The decision page and the evidence keep the numbers, and name the last commit that held the code.

**Before: counted on `main`, commit `fbe6688`, 28 Dec 2026:**
- 387 modules, 80,039 lines and 4,612 functions in the whole repo (`docs/CODEMAP.md`).
- 83 modules directly in `agentic_reporting/`.
- Product files over 600 lines, by their names of that day: `chat.py` 1,350, `blocks.py` 1,075, `schema_graph.py` 999, `ingest/describe.py` 987, `ontology.py` 912, `forecast_chat.py` 852, `graphdb.py` 808, `service.py` 718, `render_html.py` 701, `demand_agent/taskstore.py` 678, `investigate/agents.py` 635, `investigate/planner.py` 628, `graph.py` 627.
- The same small helper in several files: `_words`, `_iso` and `_now` in 4 each; `new_id`, `_pct`, `_round` and `_month` in 3 each.

**What was done, in this order:**
1. **Delete:** eight commits took out 101 files, 75 of them Python, and 16,785 lines (JSON files are not in the lines). Gone: the learning loop, the section writer, the AgentCore and AWS Context trials, two model providers nothing used, the old page and the first demo's Terraform.
2. **Move:** eighteen commits only move. One sorts the package into folders, and one does the same for the tests. Fifteen split sixteen big files into packages of small modules. One puts the question reader's model call beside the reader.
3. **Tidy:** shared helpers have one home, such as `core/text.py`, `core/clock.py` and `core/aws_clients.py`. Every agent has its `agent.yaml` and its prompts as files.

**After: counted at commit `1aad188`, 29 Dec 2026** (Python files and lines, every line counted):

| | Before | After |
|---|---|---|
| Modules directly in `agentic_reporting/` | 83 | 1 |
| Product files over 600 lines | 13 | 0 |
| Product files over 400 lines | 29 | 13 |
| Product: `agentic_reporting`, `demand_agent`, `forecasting`, `sales_pipeline` | 288 files, 55,804 lines | 468 files, 59,924 lines |
| `finetuning/` | 28 files, 4,675 lines | 19 files, 3,355 lines |
| Tests | 214 files, 45,673 lines | 240 files, 47,208 lines |

All thirteen files that were over 600 lines are packages now, each with a README. The three new folders are `workflows/tower/` (1,861 lines), `agents/action/` (1,621) and `agents/improvement/` (1,616).

**What stays from ADR-0039.** Its limits for new code hold: 400 lines for a module, 50 for a function. The 600 is the new ceiling for the old files. The list of exceptions in `ruff.toml` may only get shorter.

</details>
