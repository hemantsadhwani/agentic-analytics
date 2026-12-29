# Start here: one case, from the watcher to the ticket

**In one line:** Sales miss their forecast, code opens a case, agents explain it, a person says yes, and one ticket is opened.

This page follows one case file by file, in the order the code runs. The case is from the sample data:
in June 2013 the forecast for all products was 11,505 units, and 9,662 were sold.

**State:** on dev since 29 Dec 2026, not on prod. Cases of July and September 2013 ran there on real
models: [the seconds, the dollars and the ticket](../runbooks/first_deploy_of_the_tower.md#record). The June case on this page has
not run on dev. Its figures are from the sample data.

## The way of a case

```mermaid
flowchart TB
    S["New sales data, or the replay button"] --> W["WATCH: code compares the month with its forecast"]
    W --> O["OPEN: one record, the case"]
    O --> I["INVESTIGATE: a planner and four specialists; typed state in one process"]
    I -->|A2A| R["REVIEW: the demand agent, another team"]
    R --> P["PROPOSE: code picks the ticket, a model writes its opening"]
    P --> U["RULES: six rules in code"]
    U --> H{"A person decides"}
    H -->|yes, second run| A["ACT: opens the ticket"]
    H -->|no| X["CLOSED"]
    A -->|MCP| T["TICKET: built-in store or Jira"]
    T --> F["OUTCOME, kept as feedback"]
    H --> F
    F -->|files| M["The improvement team"]
```

There are **two short runs** of a state machine. A state machine is a list of steps that AWS runs in order.
The first run ends at "a person decides". The person's yes starts the second. Nothing waits inside AWS.

## Step by step

Paths are inside `agentic_reporting/`, unless they start with another folder of the repo.

### 1. Something starts a look
| Start | File |
|---|---|
| A good run of the sales pipeline: an EventBridge rule, which starts work when AWS reports an event | `infra/modules/app/tower.tf` |
| The replay button: a past month of the sample data, run again | `web/src/screens/ControlRoom.tsx`, `api/routes/tower.py`, `workflows/tower/replays.py` |

Both start the state machine `infra/modules/app/tower.asl.json.tftpl`. For the button, `workflows/tower/runs.py`
does it, after `workflows/tower/caps.py` has checked what replays may cost today.

Each press takes the next month in turn. The turn is remembered for one hour, so a new sitting starts with
June 2013. The warm-up link before a demo starts a replay too, and uses up no turn.

Every step is one call of one Lambda function: `workflows/tower/handler.py`.

### 2. Watch: code, no model
- `workflows/tower/watch.py` compares each forecast with the sales. June 2013 is outside its 80% range.
- `workflows/tower/sighting.py` writes the title: "All products sold 16% under forecast in June 2013".

### 3. Open: the case is a record
- `workflows/tower/records.py` says what a **case** is, and which moves it may make.
- `workflows/tower/opening.py` makes it, with a trace id and the **release** that opened it.
- `workflows/tower/store.py` keeps it in the state table. A case only goes forward.
- `workflows/tower/steps.py` holds one function for each step from here on.
- Its first one checks the day's caps. A case that a limit stops closes as `stopped_by_limit`, not as `failed`.

### 4. Investigate: a team in one process
- `workflows/tower/investigate.py` asks the team through its typed way in, `agents/investigation/change.py`.
- `agents/investigation/graph.py` is the team: plan, ask the specialists at the same time, check, write.
- The specialists talk through **typed state**: records with fixed fields, in one process. No protocol is needed.
- `agents/investigation/checker.py` checks each number. `agents/investigation/writer.py` writes the lines.
- The answer: units fell from 14,973 in May to 9,662 in June. The channel Reseller holds most of the fall.

### 5. Review: another team's agent, over A2A
A2A is the open protocol for giving another agent a job.
- `workflows/tower/review.py` asks. `core/demand_review/tower.py` sends the request as the tower itself: no person is signed in.
- `core/demand_review/client.py` does the A2A call, with signed tokens.
- On the other side: `demand_agent/door.py` checks who asks, `demand_agent/worker.py` tests the models again, and `demand_agent/verdict.py` decides by code.
- The verdict here: `watch`, so look again next month. Without an answer in three minutes the case goes on without one.

### 6. Propose: code picks, a model writes
- `choose_ticket` in `workflows/tower/records.py` picks the ticket. One part holds most of the change, so it is a `sales_change` for the sales managers.
- `agents/action/propose.py` lets a model write the title and the opening: the sales against the forecast.
- `agents/action/draft_check.py` checks them. After one failed repair, code writes the opening too.
- `agents/action/facts.py` adds code's sentences: "The Reseller channel fell by 5,937 units from the month before, more than the whole change. Please check what changed there."

### 7. Rules: before a person is asked
`agents/action/rules.py` checks six rules. Who may get a ticket is in `specs/tickets.yaml`. A broken rule closes the case.
Then `steps.py` sets the case to `wait_for_person`, and the first run ends.

### 8. A person decides
**This is the only way to a ticket.**
- The page: `web/src/screens/Approvals.tsx`, or the case itself, `web/src/screens/CasePage.tsx`.
- `api/routes/tower.py` checks the role. `workflows/tower/caller.py` says who may see and decide which case.
- `agents/action/desk.py` writes the audit row first (`core/audit.py`), then the case, then the feedback. A yes starts the second run.
- Nobody decides for 30 days (7 for a replay): the case closes as `not_decided`. Silence is never a yes.

### 9. Act: one ticket, over MCP
MCP is the open protocol for calling a tool.
- `agents/action/act.py` needs a stored yes. It calls the tool through `agents/action/tickets_client.py`.
- `agents/action/tickets_lambda.py` is the other side. It lets one role write: the tower's step function.
- `agents/action/ticket_opening.py` makes sure that one case gets one ticket, also after a crash.
- The ticket goes to the built-in store, or to Jira (`agents/action/tickets_jira.py`). The case closes as `ticket_opened`.
- Does the ticket system fail? The yes is kept, and the case shows it (`yes_kept`). After two minutes any approver may send
  the same decision again (for a replay case, its owner). There is no second ticket and no second audit row.

### 10. Feedback: what the improvement team reads
- `agents/action/signals.py` records the yes, no or edit, and later the outcome of the ticket.
- `core/feedback.py` keeps every signal in one shape: `core/feedback_record.py`.
- `core/feedback_export.py` writes one file a night to S3.
- `agents/improvement/collect.py` reads those **files**. The team never calls the product, and the product never calls the team.

## Where each question is answered

| Question | Answer |
|---|---|
| How do the agents talk? | Typed state in one team, A2A to the demand agent, MCP to the tickets, files to the improvement team ([ADR-0054](../adr/0054-how-the-agents-talk.md)) |
| Where does a person decide? | Step 8, for every ticket. Every fix by the improvement team is a pull request, and every release to prod needs an approval |
| Where is feedback written? | `agents/action/signals.py` for a case, `api/routes/tower.py` for thumbs, `agents/sales_chat/signals.py` for the chat ([ADR-0056](../adr/0056-one-feedback-record.md)) |
| Where are versions stamped? | On the case when it opens (`workflows/tower/opening.py`), on the spans of text model calls (`core/stamps.py`), on the drafted ticket, and on each feedback record ([ADR-0057](../adr/0057-prompts-agents-and-releases-have-versions.md)) |
| Where does the live board come from? | `workflows/tower/board.py`: one row for each step, written as the work happens |
| Where are the prompts? | `agents/<agent>/prompts/*.md`. Beside them `agent.yaml` says what the agent is and may do |

## See it run

Offline, without AWS and without a paid model. It needs the sample data ([how to get it](../../README.md#try-it)):
```
python -m eval.tower_eval --fake
python -m eval.action_eval --fake
```
The first runs every replay month up to "waiting for a person", and then again with every worker killed once.
The second drafts 21 tickets with scripted writers, and checks each.

The step from a yes to a ticket, in a small Jira on your computer:
```
python -m pytest tests/agents/action
```

## Read next
1. [The tower's README](../../agentic_reporting/workflows/tower/README.md): one line for each of its files.
2. [ADR-0053](../adr/0053-sales-control-tower.md): why the data starts the work, and not a question.
3. [The runbook](../runbooks/control_tower.md): how to look after it on AWS.
4. [Page 1 of the guide](01-the-problem.md): why code checks every number.

## New words
| Word | Meaning |
|---|---|
| case | One series and month that needs a look, from the first sign to the outcome |
| series | One line of sales over time, such as bikes in Germany |
| 80% range | The band around a forecast that should hold 8 of 10 months |
| trace | The record of one piece of work: every step and model call, with its time and cost |
| release | One version of the product, named after its commit |
| Lambda | AWS runs a function when it is called, and nothing in between |
