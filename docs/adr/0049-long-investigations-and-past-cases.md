# 49. How does an investigation run for longer than one request, and remember what it found?

**Status:** built and tested offline, 28 Dec 2026. Not deployed. Off by default.

**In one line:** A long "why did it change?" question runs as a job of short steps on AWS Step Functions, a person approves its answer, and what it found becomes a hint for the next question, never a fact.

## The problem
The quick investigation lives inside one web request. It has 75 seconds and two rounds, and it is lost if the worker dies.
Some questions need more rounds, and a person to approve the answer before it is used.
The product also forgets. When the same question comes back in other words, it starts from nothing.

## What we chose

```mermaid
flowchart LR
    A[Start: who, budget, one data version] --> B[Choose tests]
    B --> C[Test: up to 4 at once]
    C --> D[Check by code, save]
    D -- not yet --> B
    D -- goal, budget or nothing new --> E[Write and check the answer]
    E --> F[A person approves]
    F --> G[(Past case: a place, no figure)]
    G -. tested first next time .-> A
```

- **Each step is one short function call with a fixed id.** Its result is kept once. A step that runs twice saves once, pays once and sends once.
- **Each step asks three things again:** is the job still wanted, may this person still read the data, is it the same version of the data? A "no" ends the job and says why.
- **Code decides when to stop:** the clearest part was found and looked into, the budget is spent, or three rounds in a row found nothing new.
- **A job that waits for an approver runs no machine.** Step Functions holds a token. After seven days the wait ends.
- **A past case holds the question and the part that moved, and no figure.** Only readers of its data can find it. Agents test that part first, on today's numbers.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| A longer web request, or one long function | A crash loses everything, and a function stops after 15 minutes. A person may need days. |
| LangGraph checkpoints, as the report run has | They save the agent's state, but something must still restart a dead worker, wait for days and limit each step. Step Functions does that. |
| A container that keeps running | It costs money while nobody asks. This design costs about $0.10 a month when idle. |
| Put past answers in the model's prompt | An old number could be read as today's, and old text could carry an order. |

## What it cannot do yet
- **It has not run on AWS.** The tests run the deployed definition in a small local interpreter, which is not the real service. One right still waits for the owner ([runbook](../runbooks/long_investigations.md)).
- **"Similar" is loose.** The same metric for another place or month often counts as similar. That costs one more query and one more sentence, because the part is always tested again.
- **More rounds are not proven to find more.** The measured questions ended after two or three rounds, once six. No question set needs many.

## Try it
```
pytest -q tests/test_long_crash.py tests/test_long_cases.py
python -m eval.long_investigation_eval --fake
```

## In short
> A long investigation is a job, not a chat turn. Every step has a fixed id and keeps its result once, so I can stop a worker at any point and the job still finishes with the same answer. Each step checks the person's rights and the data version again. The approver's wait costs nothing. What was found is kept as a hint: which part moved, with no number. The next question tests that part first, and only people who may read the data can ever find it.

## New words
| Word | Meaning |
|---|---|
| state machine | A list of steps and arrows that Step Functions follows, with retries and waits |
| task token | A long secret for one waiting step; whoever returns it wakes the job |
| step ledger | The record of each step's result, written once under the step's id |
| past case | What an approved investigation found: the question, the periods and the part |
| similarity | A number up to 1 for how close two questions are in meaning |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**The definition.** `infra/modules/app/long_investigation.asl.json.tftpl` is the only copy. Terraform deploys it, and `eval/state_machine.py` runs the same file in the tests. The interpreter refuses any field it does not know.

**The steps.** `start`, then rounds of `choose.N`, `test.N.<task>` (up to four at once), `check.N`, `save.N`; then `write`, `ask`, `finish`. A repeat of a step reads its kept result.

| Rule | How | Where |
|---|---|---|
| A result is kept once | A create-only write under `<job>.<step>`; the first one wins | `ledger.py` |
| Dollars count once | The step's id is a mark in the same write as the dollars | `day_budget.spend_once`, `ledger.py` |
| A late repeat never moves a job back | Progress moves forward only, by round and place | `records.py` |
| The first decision wins | `approve`, `reject`, `cancel` and `expired` share one create-only record | `records.py` |
| Results above 200 KB go to S3 | `reports/long/<job>/<step>-<hash>.json`, deleted after 90 days | `ledger.py`, `artifacts.tf` |
| Rights come from the sign-in service, now | The groups in the first token are never used | `access.py`, `steps.py` |
| One version of the data | A hash of the warehouse, the forecast store and the metric definitions, compared before a step and before its result is kept | `data.py`, `step.py` |
| Another person's job | The same 404 as a made-up id | `desk.py` |
| Who approves | The product's own rule: an approver, and not the person who asked | `approval.check_decision` |

**The limits of one job** (`skills/investigate-a-change/long.yaml`): $0.05, 60 model calls, 8 rounds, 3 rounds with nothing new, 6 hours of work, 5 jobs a day and one running job for each person. A step may pass the dollar cap by the calls already running. What a worker spent before it died, without keeping a result, is not in the books: nobody can know it.

**When the answer fails its checks,** the job fails, nobody is asked, and the alarm rings. There is one exception, by code: the check also reads number words, so a data note titled "... on one or two days a month" failed a correct answer. The exact quoted titles of the cited notes are left out of a second check, and nothing else is.

**Past cases.** Saved only after an approval, only when a part stood out, and never when missing data could look like a part. Each carries its readers, its metric and an end date 180 days later. The search filters by readers and metric inside S3 Vectors; then code reads the case from the store and checks its readers again. No text of a case enters a prompt or a query: code looks up the part in today's data first. An answer that used a case is open only to people who may read the case too. A person can delete one case; "forget everything" deletes all of theirs.

**Proof, offline.**

| Claim | How it was tested |
|---|---|
| A worker is stopped halfway and the job still finishes | Two jobs make 57 writes in their steps. The worker was stopped before each one and after each one, once per run: 114 runs. Every run ended with the same stored records, files, cases and dollars (`tests/test_long_crash.py`) |
| A lost reply, a step that comes twice, a step that comes late | The same comparison for every step (same file), and once on the DynamoDB and S3 code with a mock of AWS (`moto`) |
| A person without access never sees a past case | Find, use in an answer, show, open by id, and a right lost after the case was kept or in the middle of a job (`tests/test_long_cases.py`) |
| Off means off | No route, no change of the environment, no resource (`tests/test_long_routes.py`, `infra/modules/app/tests/long_investigation.tftest.hcl`) |

**Measured with real models** (28 Dec 2026, DeepSeek V3.2 and Titan embeddings on Amazon Bedrock, whole jobs on a laptop, stores in memory, no forecast store). 13 development questions, one run after the last change: `eval/results/long_investigation_eval_2026-12-28.json`. One worker was stopped in every job.

| Measured | Number |
|---|---|
| Jobs that ended with an approved answer | 13 of 13 |
| Labelled right by the investigation eval's own code | 11 of 12 (one question has no label). An earlier run of the same day: 12 of 12 |
| Cost of a job | $0.0023 on average, $0.0061 at most; $0.0136 at most in the earlier run |
| Dollars in the books against dollars at the models | the same in every job |
| Paid again after the lost reply | nothing |
| Time to the answer | 5 seconds in the middle, 22 at most, without the starts of Lambda and Step Functions |
| Rounds | 2 for the eleven questions where a part stands out; 3 for the other two, and 6 for one of them in the earlier run |
| Spent on this page's measurements | $0.09 |

The one "wrong number" is a percent inside one product group (Caps, -15.8% to -11.1%). The eval's label does not know such lines. The figure was checked by hand with SQL and is right; the label stays as it was given. The label counts a driver as found when a table shows it, so "right" does not mean the text names it. The quick investigation already answers these questions right, so the label is no news about quality. The run shows that jobs end, and what they cost.

**Similarity** (Titan, 512 numbers, three groups of four pairs written for this test): the same question in other words 0.90 to 0.98; the same metric for another place or month 0.47 to 0.86; another question 0.21 to 0.32. The limit is 0.6, set before the first run. So it finds the same question, drops the unrelated ones, and lets most of the middle group in.

**Idle cost:** about $0.10 a month, the one alarm. Step Functions bills each state change, and a waiting job makes none. The price of the state changes of one job is not in the table above: it was not measured.

**Decided here, small:** the steps run from the chat's zip, as the report function does, because the service image has no runtime for events. A waiting job does not count as running, so the person may start another. A person who approves sees the 200 newest waiting jobs.

</details>
