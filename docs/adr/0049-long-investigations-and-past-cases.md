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
- **Each step asks three things again:** is the job still wanted, may this person still read the data, is it the same version of the data? A "no" ends the job and says why. Once the answer is written it stands on one version, so only the right to read is still asked.
- **Code decides when to stop:** the clearest part was found and looked into, the budget is spent, or three rounds in a row found nothing new. A percentage has no parts that add up, so it ends after one round.
- **A job that waits for an approver runs no machine.** Step Functions holds a token. After seven days the wait ends. When Step Functions cannot be woken, the API does the last steps itself, once.
- **A past case holds the question and the part that moved, and no figure.** Only readers of its data can find it. Agents test that part first, on today's numbers.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| A longer web request, or one long function | A crash loses everything, and a function stops after 15 minutes. A person may need days. |
| LangGraph checkpoints, as the report run has | They save the agent's state, but something must still restart a dead worker, wait for days and limit each step. Step Functions does that. |
| A container that keeps running | It costs money while nobody asks. This design costs about $0.30 a month when idle. |
| Put past answers in the model's prompt | An old number could be read as today's, and old text could carry an order. |

## What it cannot do yet
- **It has not run on AWS.** The tests run the deployed definition in a small local interpreter, which is not the real service. One right still waits for the owner ([runbook](../runbooks/long_investigations.md)).
- **"Similar" is loose.** The same metric for another place or month often counts as similar. That costs one more query and one more sentence, because the part is always tested again.
- **More rounds are not proven to find more.** Eleven of the thirteen measured questions ended after two rounds, one after one and one after six. No question set needs many.
- **It cannot explain a percentage.** It shows how each part's own percentage moved, and says that no part explains the change.
- **The knowledge graph has no version.** What it said is kept with the job, but nobody can see whether the graph changed in between. An answer that used it says so.
- **It does not read learned words.** A word the product learned from its users ([ADR-0046](0046-learning-new-names.md)) works in the chat. In a long investigation it is an unknown word, and the question is refused.

## Open questions for the owner
Nothing was changed for these three. They are choices about people, not faults in the code.

1. **The person who asked reads the full answer before anybody approves it.** The page marks it "Checked by code, not approved yet". Should they see only that it waits?
2. **A past case shows the exact words of the question** to everybody who may read the same data. Should it show only the metric, the periods and the part?
3. **An approver can open any job that ever waited for an approver,** also a rejected or cancelled one, while it is stored (90 days) and if they may read its data. Should that end with the decision?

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

**The definition.** `infra/modules/app/long_investigation.asl.json.tftpl` is the only copy. Terraform deploys it, and `eval/state_machine.py` runs the same file in the tests. The interpreter refuses any field it does not know, at every level (`eval/state_machine_rules.py`). It also plays a step that passes its time limit while its worker still runs.

**The steps.** `start`, then rounds of `choose.N`, `test.N.<task>` (up to four at once), `check.N`, `save.N`; then `write`, `ask`, `finish`, and `keep` for the past case. A repeat of a step reads its kept result.

**When something does not answer.**

| What fails | What happens |
|---|---|
| A worker dies or passes its time limit | Up to 4 more tries, a few seconds apart |
| Another service is down (sign-in, table, index) | Up to 10 more tries, at most 60 seconds apart. That is up to 7 minutes, and about half of it on average, because Step Functions picks each pause at random below the limit |
| It is down for longer, before the job waits for an approver | The job fails, also when its answer was just written. The alarm rings, the person may start again |
| It is down for longer, once the job waits | The job keeps waiting with its answer and its decision. The next look at it, 10 minutes after the decision, does the last steps |
| Only the past case cannot be saved | The approval stands. `keep` has its own tries; then the alarm rings, and a later look at the job tries again |
| The wake-up fails, or an operator stopped the run | The API runs `finish` and `keep` itself: the same code and the same records. If the run wakes later after all, it changes nothing |
| Nobody ends the wait | A decision after the end of the wait is refused, and ends it. So does the first look one hour later |
| A result cannot be saved after the models were paid | Each new try pays them again, up to 11 times. Each lost attempt is counted on the person's day and on the shared day, but not in the job's own figure. If the books are down too, only the log has it |
| Many jobs in a list need their last steps | A list does a little: it stops at the first failure and after 2 seconds, and never saves a past case. Opening a job does all of it |

| Rule | How | Where |
|---|---|---|
| A result is kept once | A create-only write under `<job>.<step>`; the first one wins | `ledger.py` |
| Dollars count once | The step's id is a mark in the same write as the dollars | `day_budget.spend_once`, `ledger.py` |
| A late repeat never moves a job back | Each place in a job has a number. The store writes the progress only when that number rises, in the write itself (`PutOptions.rising`, in every store) | `records.py`, `store/` |
| The first decision wins | `approve`, `reject`, `cancel` and `expired` share one create-only record | `records.py` |
| Results above 200 KB go to S3 | `reports/long/<job>/<step>-<hash>.json`, deleted after 90 days, also after the feature is switched off | `ledger.py`, `artifacts.tf` |
| Rights come from the sign-in service, now | The groups in the token are never used. Every step, start, cancel and decision asks anew. For looking only, the API keeps the reply for **30 seconds**, because an open page asks again and again | `access.py`, `steps.py`, `desk.py` |
| Who may read an answer | The readers of the sales data, of every document it names and of every past case it tested, all at once. They are kept with each finding when it is made. A source that cannot be looked up is open to nobody | `rounds.py`, `step.py` |
| One version of the data | A hash of the warehouse, the forecast store, the metric definitions, and the promotions and data notes, compared before a step and before its result is kept. **Not in it:** the knowledge graph and the ranking inside the document index | `data.py`, `step.py` |
| An answer says what it was made on | "Made on data complete to ...", in the text | `answer.py` |
| Another person's job | The same 404 as a made-up id | `desk.py` |
| Who approves | An approver, and never the person who asked. The reports have a switch for that second half (`REPORT_FOUR_EYES`); here it is always on | `desk.py`, `approval.check_decision` |

**The limits of one job** (`skills/investigate-a-change/long.yaml`): $0.05, 60 model calls, 8 rounds, 3 rounds with nothing new, 6 hours of work, 5 jobs a day and one running job for each person. A step may pass the dollar cap by the calls already running. What a worker spent before it died, without keeping a result, is not in the books: nobody can know it. The same holds for the second of two live attempts of one step, and for the one embedding that saves a past case (its question, well under a thousandth of a cent).

**When the answer fails its checks,** the job fails, nobody is asked, and the alarm rings. There is one exception, by code: the check also reads number words, so a data note titled "... on one or two days a month" failed a correct answer. The exact quoted titles of the cited notes are left out of a second check, and nothing else is.

**What is checked.** The whole text as a person reads it, with the sentences that code adds: the data's last day, the clearest part, and the past cases.

**When no part explains it.** The answer says "No part that was measured explains the change by itself" when no part stands out. The text is then written without the splits inside a part that holds under 10% of the change or moved against it. They stay on the page under "What was found".

**Past cases.** Saved only after an approval, only when a part stood out, and never when missing data could look like a part. Each carries its readers, its metric and an end date 180 days later. The search filters by readers and metric inside S3 Vectors; then code reads the case from the store and checks its readers again. No text of a case enters a prompt or a query: code looks up the part in today's data first. An answer that used a case is open only to people who may read the case too. A person can delete one case, and an operator can delete one by its id ([runbook](../runbooks/long_investigations.md)). "Forget everything" deletes all of the person's cases, also while the feature is off. It also leaves a mark with the time, for a person who has a long job or a case: a job asked before it, still running or waiting, keeps its answer but leaves no case. Rows in the index whose case is gone or expired are deleted by the next search that meets them, and take no other case's place.

**Proof, offline.**

| Claim | How it was tested |
|---|---|
| A worker is stopped halfway and the job still finishes | Two jobs make 69 writes in their steps. The worker was stopped before each one and after each one, once per run: 138 runs. Every run ended with the same stored records, files, cases and dollars (`tests/test_long_crash.py`) |
| A lost reply, a step that comes twice, a step that comes late | The same comparison for every step (same file), and once on the DynamoDB and S3 code with a mock of AWS (`moto`) |
| A step is stopped four times, or on its last try too; two attempts of one step are alive at once | Each of the nine steps, by a kill and by a time-out: the last try ends in the same records, or the job ends in order. Two live attempts give one result (same file) |
| An approval is not lost | New data, a pause, a run that cannot be woken, a sign-in service or an index that is down (`tests/test_long_ends.py`) |
| Nobody reads more than their sources allow | A document that is gone, a right that is lost, a past case whose test failed (`tests/test_long_readers.py`) |
| A person without access never sees a past case | Find, use in an answer, show, open by id, and a right lost after the case was kept or in the middle of a job (`tests/test_long_cases.py`) |
| Off means off | No route, no change of the environment, no resource, and the service loads no module of it. Two things stay. One rule deletes old files. "Forget everything" looks for the person's long jobs and past cases: it deletes the cases and leaves its mark only when there is one of either, and stores nothing else (`tests/test_long_ends.py`, `tests/test_long_routes.py`, `infra/modules/app/tests/long_investigation.tftest.hcl`) |

**Measured with real models** (28 Dec 2026, DeepSeek V3.2 and Titan embeddings on Amazon Bedrock, whole jobs on a laptop, stores in memory, no forecast store). 13 development questions, one run after the last change to what a model sees: `eval/results/long_investigation_eval_2026-12-28.json` (the date inside it is 27 Dec, because it is in UTC). One worker was stopped in every job.

| Measured | Number |
|---|---|
| Jobs that reached an answer that passed its checks | 13 of 13. **The test program approved them all itself**, right or wrong; no person judged them |
| Labelled right by the investigation eval's own code | 12 of 12 (one question has no label). Two earlier runs: 12 and 11 of 12 |
| Cost of a job | $0.0021 on average, $0.0117 at most; $0.0136 at most in an earlier run |
| Dollars in the books against dollars at the models | the same in every job |
| Paid again after the lost reply | nothing |
| Time to the answer | 3 seconds in the middle, 19 at most, without the starts of Lambda and Step Functions |
| Rounds | 2 for eleven questions; 1 for the question about a percentage; 6 for the one where no part stands out |
| Spent on this page's measurements | $0.15 |

One more run, just before the last one, was labelled 0 of 12. The answer then began a sentence with "Made on" and today's date, and the label knows no such date. The date went out of the text; the label was not changed. The 11 of 12 came from a percent inside one product group (Caps). It was right by a check with SQL, but it explained nothing, and such lines are no longer told as an explanation. The label counts a driver as found when a table shows it, so "right" does not mean the text names it. The quick investigation already answers these questions right, so the label is no news about quality. The run shows that jobs end, and what they cost.

**Similarity** (Titan, 512 numbers, three groups of four pairs written for this test): the same question in other words 0.90 to 0.98; the same metric for another place or month 0.47 to 0.86; another question 0.21 to 0.32. The limit is 0.6, set before the first run. So it finds the same question, drops the unrelated ones, and lets most of the middle group in.

**Idle cost:** about $0.30 a month: the one alarm reads three metrics. Step Functions bills each state change, and a waiting job makes none. The price of the state changes of one job is not in the table above: it was not measured.

**Decided here, small:** the steps run from the chat's zip, as the report function does, because the service image has no runtime for events. A waiting job does not count as running, so the person may start another. A person who approves sees the 200 jobs that have waited longest, so an old one is never pushed off the list.

</details>
