# Plan: the Sales Control Tower

**Size:** risky (a new workflow, a first action outside the product, a new right between two agents, every file path)
**Date:** 2026-12-29
**Status:** approved by the owner on 29 Dec 2026. **Built the same day. On dev and live on prod since 29 Dec 2026, except the improvement team, which is on dev only.** Cases ran on real models: [on dev](../runbooks/first_deploy_of_the_tower.md#record), [on prod](../runbooks/prod_and_deploys.md#record-the-move-of-29-dec-2026). The [record](#record) at the end says what was proven, and what was not.

## Goal
The product watches sales by itself, explains each miss, proposes one next step and waits for a person. Every decision becomes feedback, and failures become tests and fixes.

**Why now.** The first screen was a question box, and nothing started by itself. The agents were there, but only for people who knew what to ask.

**What stays.** The investigation team, the demand agent, the forecasts, the sales pipeline and the Operations page are used as they are. The chat stays, on its own page.

## The design in one picture

```
new data ─> WATCH (code) ─> CASE ─────────────────────────────────────────────┐
                              │                                               │
      INVESTIGATE  code splits ─> [sales | forecast | documents | relations]  │
                   ─> code checks ─> checked writer        (LangGraph)        │
                              │ A2A                                           │ every step:
      DEMAND AGENT  own team, own data, own deployment                        │ trace + feedback
                              │                                               │
      ACTION  model drafts ─> rules (code) ─> person approves ─> tool ─> log  │
                              │ MCP                                           │
      TICKET  built-in store, or Jira                                         │
                                                                              ▼
      IMPROVE  collect ─> group ─> diagnose ─> failing test ─> fix ─> gate ─> pull request
```

One case is **two short runs** of AWS Step Functions, the service that runs steps in order and starts a failed one again. The first ends at "wait for a person". The person's yes starts the second. LangGraph, a library for agent workflows, runs inside the steps that think.

## How the agents talk

| Between | How | Why |
|---|---|---|
| Specialists inside one team (planner, sales, forecast, documents, relations, writer) | Typed objects in the LangGraph state, one process | One owner, one deployment. A protocol would add cost and no value. |
| An agent and a tool or outside system (forecast store, tickets) | MCP, the open protocol for calling a tool | One call, one result, no judgement. The right to write sits in one place. |
| The tower and the demand agent | A2A 1.0, the open protocol for giving another agent a job; typed parts, signed tokens | Another team owns forecasts, with its own data and its own person who signs. |
| The improvement team and the product | Files: the feedback file, traces, a pull request | It works offline and must hold no run-time rights. |

So there is one A2A link, on purpose ([ADR-0054](../adr/0054-how-the-agents-talk.md)).

## Tech stack

| Layer | Technology | Before this plan |
|---|---|---|
| Screen | React 19, Vite, TypeScript, Tailwind, the AG-UI live stream | have; new screens |
| Front door | CloudFront, API Gateway, FastAPI on Lambda, Cognito with Google sign-in, roles | have |
| Case workflow | AWS Step Functions (standard), one Lambda call for each step, two runs for each case | new; same pattern as [long investigations](../adr/0049-long-investigations-and-past-cases.md) |
| Agent workflows | LangGraph: reports, investigations, and a new one for the action | have + one new |
| Agent to agent | A2A 1.0: `a2a-sdk` on the agent's side, plain HTTP on the caller's | have |
| Tools | MCP: the forecast server (5 read tools), a new tickets server (2 tools) | have + one new |
| Models | Amazon Bedrock in Mumbai: Gemma 3 12B, DeepSeek V3.2, Titan embeddings, a tuned Nova reader; Bedrock Guardrails | have |
| Triggers | An EventBridge rule on "the sales pipeline succeeded" | new rule |
| State | DynamoDB (cases, tickets, feedback), S3, S3 Vectors, Aurora DSQL, Neptune graph sessions | have; new kinds of items |
| Watching the product | OpenTelemetry traces in CloudWatch, `/ops`, alarms | have; new stamps |
| Delivery | Terraform, GitHub Actions, a release record | have; gate and record extended |
| Outside system | A built-in ticket store; Jira Cloud REST v3 as the second one | new |

## The new parts

### 1. Watch: code, no model
- It starts when a run of the sales pipeline succeeds, and from the replay button.
- It compares the closed month with its forecast. Sales outside the range open a case. A source whose data stops inside the month opens a data-gap case.
- At most 5 cases a run, the biggest miss first. One live case for each series and month.
- **The replay button** runs one past month of the sample data again, because that data ends in November 2013. The screen says "replay".
- A replay belongs to who pressed the button: a signed-in person, or one visitor's session. Nobody else sees it.
- Its cost has a cap: $0.20 a day for all visitors together, and $0.20 a day for each signed-in person.
- Decision: [ADR-0053](../adr/0053-sales-control-tower.md).

### 2. Case: one record, one workflow
- Steps: open → investigate → review → propose → rules → wait for a person → act → close. The review happens only when sales were outside the range.
- A case can close early at every step, and it says how it closed.
- A live case that nobody decides in 30 days closes as "not decided". Silence is never a yes. A replay case closes, and is deleted, after 7 days.
- **Nothing waits inside AWS.** The first run ends when the case waits for a person, and the case stays in the state table. A yes starts the second run, which opens the ticket. The other way, a run that waits for a token, needs the right `states:SendTaskSuccess`. AWS can only grant that for all state machines ([why](2026-12-28-long-investigations.md)).
- When a new replay case waits for a person, the same owner's older undecided replay cases close, not before.

### 3. One action behind an approval
- **Code picks the ticket.** A data gap goes to the data team. The verdict "raise at the next model review" goes to demand planning. A real change with a clear part goes to the region's sales manager. When nothing stands out, there is no ticket.
- **A model writes the words:** a title and at most three sentences, from typed facts. Code checks every number, the cause words and the length. One repair.
- **Rules in code come before the person:** allowed kind, allowed owner, one ticket for each case, a daily cap, no personal data, safe text.
- **An approver says yes, no, or yes with an edit** and a reason code. Each writes one audit row.
- **A tool opens the ticket**, in the built-in store or in Jira. A ticket from a replay is marked as one.
- **The outcome** comes back with the closed ticket: the cause was confirmed, it was not the cause, or no action was needed.
- Decision: [ADR-0055](../adr/0055-one-action-behind-an-approval.md).

### 4. One feedback record
Twelve signals share one shape: yes, no, edit, dismiss, two thumbs, a correction, four signals from code, and the outcome. It holds codes and ids, never typed text. A file with one JSON record on each line goes to S3 every night. Decision: [ADR-0056](../adr/0056-one-feedback-record.md).

### 5. Versions
- Prompts are files, and the trace of a text model call names the agent, the prompt's hash and the release. A hash is a short fingerprint of a text: another text, another hash.
- Each agent has an `agent.yaml`: its job, owner, pattern, models, prompts, tools, limits and tests.
- The release record keeps, for each agent, its prompts, models and scores.
- A release gate asks 34 fixed questions of the real models before prod. Below the pass marks, there is no promote.
- Decision: [ADR-0057](../adr/0057-prompts-agents-and-releases-have-versions.md).

### 6. The improvement team
| Step | Who | Rights |
|---|---|---|
| Collect failures from the feedback file and the Operations records | code | reads prod records |
| Group them by agent, signal, reason and prompt; name each group | code, then Gemma 3 12B | the same |
| Diagnose, one agent for each group, at most 5 at once | Gemma 3 12B | read only: traces, that agent's prompt and spec |
| Write a test that fails today | DeepSeek V3.2; code proves that it fails | the repo, tests only |
| Fix a prompt file or a spec file | DeepSeek V3.2 | only prompt files and `specs/*.yaml`, by a path rule in code; some are locked |
| Gate: new tests pass, the known and the hidden set do not drop, cost and time within 10% | code | the fixer never sees the hidden set |
| A note and a pull request | code | a person approves; nothing merges by itself |

The first three steps run on AWS and read users' traces. The others run in GitHub Actions and read only typed diagnoses. So no side can both read what people typed and write the repo. Decision: [ADR-0058](../adr/0058-the-improvement-team.md).

### 7. Screens

| Address | Screen | Shows |
|---|---|---|
| `/` | Control room | open cases, approvals waiting, agents at work, cost today, the live board, the replay button |
| `/cases` | Cases | finding, investigation, demand review, proposed action, decision, ticket, outcome |
| `/approvals` | Approvals and audit trail | what waits; every decision with who, when and why |
| `/agents` | Agents | one card for each agent, from its `agent.yaml`, the release record and `/ops` |
| `/ops` | Operations | as today, plus a filter by agent |
| `/quality` | Quality | scores by agent and release, feedback by week, improvement notes, the planted-fault result |
| `/ask` | Ask | today's first screen, moved. The old addresses keep working |

A case opens inside the control room. The board shows each step as it happens. A "warm up" link, pressed before a demo, wakes the functions and the graph database and starts one replay, so that a case is waiting. Nothing runs at night for the demo.

### 8. Folders

```
agentic_reporting/
  agents/            sales_chat  report  investigation  action  improvement
                     each: agent.yaml, prompts/, evals/
  workflows/tower/   watch, case steps, records
  core/              models, guards, number checker, tracing, state, sign-in, budgets, prompt loader
  data/              warehouse, ontology, documents
  api/               routes, service
demand_agent/        its own package: it is deployed apart
```

Decision: [ADR-0059](../adr/0059-one-folder-per-agent-and-lean-code.md).

## Lean code
A new engineer must be able to open a folder and follow it. The order is delete, then move, then tidy.

- **A file is deleted only when three things hold.** No live path imports it. No CI job, workflow, Terraform file or runbook names it. Its proof stays: the decision page keeps the numbers and names the last commit that held the code.
- **One home for each helper.** Before, small helpers such as `_iso` and `_now` existed in four files each.
- **No product file over 600 lines.** Thirteen were on 28 Dec, and none on 29 Dec. The names are in [ADR-0059](../adr/0059-one-folder-per-agent-and-lean-code.md). Each is split by job, not by size.
- **Three kinds of commit, never mixed:** delete, move, change.
- **Behaviour is locked.** Before and after each step all tests pass and every offline eval prints the same numbers.
- **A README in every folder,** and one page that follows a case from the watcher to the ticket, file by file.

## Test cost
A cheaper model is the wrong saving for a pass mark. A test on Gemma 3 4B says nothing about a product that runs on Gemma 3 12B.

| Kind of run | Model | Cost |
|---|---|---|
| Every test and offline eval | the fake provider | $0 |
| A repeated test on real models | **recorded replies**: each real reply is kept once, under the hash of model, prompt and settings | $0 until one of them changes |
| The release gate | the product's own models, only for agents that changed | cents (an estimate) |
| Wiring checks: does the stream arrive, is the trace stamped | Gemma 3 4B | about half of today (an estimate) |
| The improvement team | Gemma 3 12B; DeepSeek V3.2 for the test and the fix | measured in its proof, not promised |

Prices for a million tokens, in and out, in Mumbai (`agentic_reporting/core/providers/pricing.py`): Gemma 3 12B $0.11 and $0.34, Gemma 3 4B $0.05 and $0.09, DeepSeek V3.2 $0.74 and $2.22.

## Reuse
Paths are inside `agentic_reporting/`, but for `forecasting/`.
- `agents/investigation/long/`: the ledger that keeps a result once, and the start of a state machine's run.
- `agents/investigation/`: the whole team, through a new typed entry. No question text is written and read again.
- `core/demand_review/client.py`: the A2A calls. `forecasting/tools.py`: `forecast_vs_actual`.
- `agents/report/approval.py` and `reviews.py`; `core/audit.py`, `ops.py`, `prompt_guard.py` and `check.py`.

## How to check it
**As of 29 Dec 2026: points 1 to 3 were done, 2 and 3 on dev ([the record](../runbooks/first_deploy_of_the_tower.md#record)). Point 4 was seen on dev and on prod: the case's page names each agent's prompt hash and the release, and Quality counted the edit; a ticket's outcome was counted on dev only. Point 5 was seen only by hand, not in a promote. Point 6 has not run. Point 7 is in [ADR-0059](../adr/0059-one-folder-per-agent-and-lean-code.md).**

1. Offline: `pytest -q`, every `python -m eval.<name> --fake`, the code map and release record checks, `terraform plan`.
2. On dev, in a browser: press the replay button on `/` and watch a case reach "waiting for a person".
3. Sign in as an approver, approve with one edit, see the ticket, close it as "cause confirmed".
4. Open the trace: it names the agent, the prompt hash and the release. `/quality` counts the edit and the outcome.
5. Start a promote with a prompt broken on purpose: the gate refuses it.
6. Give the improvement team one planted fault: a pull request appears with a failing test, a prompt change and a note.
7. Lean: product lines before and after, no module without a user, the files over 600 lines by name.

## What will not be claimed
- The watcher is code. It is never called an agent.
- The product does not run without people: a person approves every action, every fix and every release.
- The replay button replays sample data, and the screen says so.
- The improvement team is described only with its planted-fault numbers. It does not "learn from real users".
- No time for a whole case is given before one is measured on dev.

## Not now
- Jira webhooks (the status is polled), e-mail or chat alerts, a second A2A agent.
- A release to a part of the users first, model tuning from the new feedback, more agent frameworks.

## Rollback
Switch the trigger rule and the replay button off, and no case is opened. The chat, the reports and the investigations do not depend on the tower. An open ticket stays where it is.

---

## Record
As of 29 Dec 2026.

| Part | State | Decision page |
|---|---|---|
| Watch, case, two runs, live board, replay button | live on prod; replays ran on real models, on dev and on prod | [0053](../adr/0053-sales-control-tower.md) |
| The tower asks the demand agent over A2A | live on prod; seen working there and on dev | [0054](../adr/0054-how-the-agents-talk.md) |
| Action agent, rules, approvals, tickets server, Jira | live on prod; tickets were opened in the real Jira after an approver's yes, from dev and from prod | [0055](../adr/0055-one-action-behind-an-approval.md) |
| Feedback record and nightly file | live on prod; the nightly export has not been seen to run | [0056](../adr/0056-one-feedback-record.md) |
| Prompt files, `agent.yaml`, release record, release gate | live on prod; the gate asked the real models by hand, then ran inside both promotes of 29 Dec 2026 and passed | [0057](../adr/0057-prompts-agents-and-releases-have-versions.md) |
| Improvement team | its AWS half is on dev only, off on prod, and has never run; its GitHub half needs the owner's steps; its proof on real models has not run | [0058](../adr/0058-the-improvement-team.md) |
| Screens | live on prod; browser tests run on prepared page data, not on a deployed site | - |
| Folders and lean code | done; no product file is over 600 lines. The product has about 60,000 lines of Python, 55,804 before the build | [0059](../adr/0059-one-folder-per-agent-and-lean-code.md) |

- **On prod since 29 Dec 2026, without the improvement team.** What was done and measured there: [the record of the move](../runbooks/prod_and_deploys.md#record-the-move-of-29-dec-2026). The seconds and the dollars of a case on dev are in [the first deploy's record](../runbooks/first_deploy_of_the_tower.md#record).
- **Not measured:** how often a real model's ticket text passes its check.
- **One thing changed while building:** the plan had one run that waits for a person. It became two short runs, and the reason is in part 2.
- **Proof, offline and free:** `python -m eval.tower_eval --fake`, `python -m eval.action_eval --fake`, `python -m eval.release_gate --fake`, `python -m eval.improvement_proof --fake` and `pytest -q`.
