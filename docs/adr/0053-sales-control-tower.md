# 53. Who starts the work: a question, or the data?

**Status:** Decided and built on 29 Dec 2026 (`agentic_reporting/workflows/tower/`). On dev and live on prod since 29 Dec 2026. Replays ran on both on real models, from the watcher to a ticket ([dev](../runbooks/first_deploy_of_the_tower.md#record), [prod](../runbooks/prod_and_deploys.md#record-the-move-of-29-dec-2026)).

**In one line:** Code watches the sales, opens a case when a month misses its forecast, the agents work on it, and a person supervises: the Sales Control Tower.

## The problem
The first screen was a question box, and nothing started by itself. A month could fall far outside its forecast, and nobody was told.
Four specialist agents and a second team's agent were ready to explain it. They waited for somebody to ask the right question.

## What we chose

```mermaid
flowchart LR
    D[New sales data] --> W{Watcher: code. Inside the forecast range?}
    W -- yes --> N[Nothing]
    W -- no --> C[Case]
    C --> I[Agents investigate]
    I --> R[Demand agent reviews the forecast]
    R --> P[One proposed ticket, checked by rules]
    P --> H[A person decides]
```

- **The watcher is code, not an agent.** "Outside the range" has one right answer, so no model is asked.
- **A miss becomes a case.** A case is one record with a title anybody understands, a finding, a decision and an ending.
- **A person supervises.** Nothing leaves the product without an approver's yes. A case nobody decides in 30 days closes as "not decided".
- **A replay shows it on sample data.** That data ends in November 2013. So a button runs one past month again, and the screen says "replay".
- **The chat stays**, on its own page.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| A model as the watcher | It costs money for each look and can be wrong about a comparison that code cannot get wrong |
| Keep the question box, and add an alert | An alert says that something is wrong. The work of finding out where stays with the person |
| Let the system act alone | A wrong ticket costs another team's time, and trust in the next one |
| Prepare a demo case every night | It pays for work nobody looks at. A link does it when it is needed |

## What it cannot do yet
- **On prod only one replay was followed.** Its seconds and dollars are in [the record of the move](../runbooks/prod_and_deploys.md#record-the-move-of-29-dec-2026). More cases were seen [on dev](../runbooks/first_deploy_of_the_tower.md#record).
- It sees only months that have a one-month-ahead forecast on record. Today's store has four, June to September 2013.
- The sales pipeline that starts it is on in dev and on prod. No look that new data started is recorded on prod yet: the recorded run came before the tower was switched on.

## Try it
```
python -m eval.tower_eval --fake
```
Every replay month, from the watcher to "waiting for a person", offline. Then once more, with every worker killed once.
One case followed file by file: [start here](../guide/start_here.md).

## In short
> The product used to wait for a question. Now the data starts the work. Code compares each closed month with its forecast. A miss becomes a case, agents explain it, and a person decides what happens. The watcher is code on purpose: a comparison needs no model.

## New words
| Word | Meaning |
|---|---|
| case | One series and month that needs a look, from the first sign to the outcome |
| forecast range | The band between a low and a high forecast; 80% of months should fall inside it |
| series | One line of sales over time, such as bikes in Germany |
| replay | A past month of the sample data, run again on request |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**When it starts.** An EventBridge rule on a successful run of the sales pipeline ([ADR-0047](0047-sales-data-pipeline.md)), or the replay button. The pipeline is not changed. At most 5 cases a run, the biggest miss first.

**Two kinds of case.** `outside_range`: the month's sales are outside the forecast range. `data_gap`: a source's data stops before the month ends.

**The moves.** `open → investigate → review → propose → rules → wait_for_person → act → close`. A data gap has no `review`. The second run is `act` alone: a person's yes starts it, and opening the ticket closes the case. **Nothing waits inside AWS** between the two runs: the case waits in the state table. From every step a case may close early. `closed_as` says how it ended: `ticket_opened`, `no_action`, `refused_by_rules`, `rejected`, `dismissed`, `not_decided`, `stopped_by_limit` or `failed`. Only a yes leads to `act`.

**One case, once.** A live case is unique by series and month. A replay case is unique by run, series and month, so the button works every time.

**A replay belongs to who started it:** a signed-in person, or one visitor's session.
- Only that owner sees, decides or replaces it. A visitor can start a replay and can never cause a ticket.
- The owner's older undecided replay cases close as `not_decided` when a case of the new run reaches `wait_for_person`, not before. So a prepared case stays usable while a new run still works.
- A replay case closes and is deleted after 7 days.
- Cost caps: $0.20 a day shared by all visitors, and a separate $0.20 a day for each signed-in person. The product's daily budget holds as well. On dev it is $0.20 too, so there everybody together is the real limit.

**Before a demo.** A "warm up" link wakes the functions and the graph database and starts one replay run, so a case is waiting. Nothing runs at night for the demo.

**What a replay finds** in the sample data ([golden file](../../eval/datasets/golden/tower_cases.json)): five cases in June 2013, four in July, two in September. August has none, so it is never replayed. A live look finds one data gap: Reseller sales of November 2013 stop on the 29th.

**Whose turn is it?** A press takes the next month in turn, for each owner. The turn is remembered for one hour after the last press, so a new sitting starts with the first month, June 2013. The warm-up uses up no turn: the next press replays the same month.

**A limit is not a failure.** Before the agents start, code checks the day's caps and the kill switch. A case that one of them stops closes as `stopped_by_limit`, and its first row says which one. No alarm rings.

**A failed step.** AWS tries a step three times. Then the case closes as `failed`, and an alarm rings.

**A kept yes.** When the ticket system fails after a person's yes, the case stays open and keeps the yes. The page shows it (`yes_kept`). After two minutes the case is on the Approvals page again, and any approver may send the same decision again; for a replay case, only its owner. That writes no second audit row and opens no second ticket.

**Model calls.** With scripted models the investigation of a case makes one to three calls. The ticket's draft adds one or two.

**The title** is written by code: "Bikes in Germany sold 18% under forecast in June 2013". The percent is of the forecast. The forecast tool's own percent is of the actual, so it is not used here.

**What a replay can find.** 15 of the 180 series-months in the production store were outside their range. The demand agent can review 14 of them; the other series is too short ([evidence](../evidence/a2a_demand_agent.md), section 4).

</details>
