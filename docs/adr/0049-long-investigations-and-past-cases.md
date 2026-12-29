# 49. How does an investigation run for longer than one request, and remember what it found?

**Status:** built and tested offline, 28 Dec 2026. Made simpler the same day, after the owner's review: no approval, and new data never stops a job. On dev since that evening, live on prod since 29 Dec 2026 ([the record](../runbooks/prod_and_deploys.md#record-the-move-of-29-dec-2026)).

**In one line:** A "why did it change?" question that needs more time than one request runs as a job of short steps on AWS Step Functions, on its own copy of the data, and what it found becomes a hint for the next question, never a fact.

## The problem
The quick investigation lives inside one web request. It has 75 seconds and two rounds, and it is lost if the worker dies.
Some questions need more rounds.
The product also forgets. When the same question comes back in other words, it starts from nothing.

## What we chose

```mermaid
flowchart LR
    Q[Quick investigation] -->|stopped at a limit, one click| A[Start: its own copy of the data]
    A --> B[Choose possible causes]
    B --> C[Look them up: up to 4 at once]
    C --> D[Check by code, save]
    D -- not yet --> B
    D -- cause found, budget or nothing new --> E[Write and check the answer]
    E --> F[Done]
    E --> G[(Past case: a place, no figure)]
    G -. looked at first next time .-> A
```

- **Every investigation starts quick.** When it stops at a limit, the page offers to continue it as a long one. Nobody has to choose beforehand.
- **Each step is one short function call with a fixed id.** Its result is kept once. A step that runs twice saves once and pays once.
- **A job reads the data it began with, to its end.** It copies two small files at the start (about half a megabyte on dev). New sales data goes live beside the old, and the job does not notice.
- **Each step asks two things again:** is the job still wanted, and may this person still read the data? A "no" ends the job and says why.
- **Code decides when to stop:** the clearest part was found and looked into, the budget is spent, or three rounds in a row found nothing new. A percentage has no parts that add up, so it ends after one round.
- **Nobody approves the answer.** An investigation only reads. Code has checked every number. What is published, a report, has its own approval.
- **A past case holds the question and the part that moved, and no figure.** Only readers of its data can find it. Agents look at that part first, on today's numbers. A wrong hint costs one more query.

**Memory and Step Functions do two different things.** The state table remembers what was found. Step Functions sees that a step failed and starts it again. The kinds of steps are fixed; the number of rounds is not.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| A longer web request, or one long function | A crash loses everything, and a function stops after 15 minutes. |
| LangGraph checkpoints, as the report run has | They save the agent's state, but something must still restart a dead worker and limit each step. Step Functions does that. |
| A container that keeps running | It costs money while nobody asks. This design costs about $0.30 a month when idle. |
| Lambda durable functions | They do the same inside the code. Newer; not compared yet. |
| Every investigation as a long one | Each step starts on its own, so a person who waits would wait longer, without the live picture of the work. |
| A person approves each answer (the first version) | Nobody expects that in a chat, and the approver may be away for days. It also needed one more AWS right. |
| Put past answers in the model's prompt | An old number could be read as today's, and old text could carry an order. |

## What it cannot do yet
- **Few jobs have run on AWS.** The record names two on dev and one on prod. The tests run the deployed definition in a small local interpreter, which is not the real service.
- **A release that changes what a metric means still stops a job.** So does one that changes the promotions or data notes an agent may cite. They are in the code, not in the data.
- **An old version of the sales numbers goes when three newer ones are there.** A job that is still at work then loses its numbers. With one load a day that is after three days, and a job may run for one.
- **It starts again, it does not take over.** The long investigation asks the same question from the beginning. The quick one's findings are not handed over.
- **"Similar" is loose.** The same metric for another place or month often counts as similar. That costs one more query and one more sentence, because the part is always tested again.
- **More rounds are not proven to find more.** Eleven of the thirteen measured questions ended after two rounds, one after one and one after six. No question set needs many.
- **It cannot explain a percentage.** It shows how each part's own percentage moved, and says that no part explains the change.
- **The knowledge graph has no version.** What it said is kept with the job, but nobody can see whether the graph changed in between. An answer that used it says so.

## Settled with the owner, 28 Dec 2026
1. **No approval.** This also ended the question who may read an answer before it is approved.
2. **A job may run for 24 hours, not 6.** The number is only a safety stop for a fault. Jobs take seconds to minutes.
3. **New data never stops a job.** The sales data was already published beside the old version; now the job uses that.

One choice is still open. A past case shows the exact words of the question to everybody who may read the same data. Should it show only the metric, the periods and the part?

## Try it
```
pytest -q tests/agents/investigation/test_long_crash.py tests/agents/investigation/test_long_cases.py
python -m eval.long_investigation_eval --fake
```

## In short
> Every investigation starts quick. If it runs out of time, it continues as a saved job. Every step has a fixed id and keeps its result once, so I can stop a worker at any point and the job still finishes with the same answer. The job reads its own copy of the data, so a new load never disturbs it. What was found is kept as a hint: which part moved, with no number. The next question looks at that part first, and only people who may read the data can ever find it.

## New words
| Word | Meaning |
|---|---|
| state machine | A list of steps and arrows that Step Functions follows, with retries |
| step ledger | The record of each step's result, written once under the step's id |
| past case | What a finished investigation found: the question, the periods and the part |
| similarity | A number up to 1 for how close two questions are in meaning |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**The definition.** `infra/modules/app/long_investigation.asl.json.tftpl` is the only copy. Terraform deploys it, and `eval/state_machine.py` runs the same file in the tests. The interpreter refuses any field it does not know, at every level (`eval/state_machine_rules.py`). It also plays a step that passes its time limit while its worker still runs.

**The steps.** `start`, then rounds of `choose.N`, `test.N.<task>` (up to four at once), `check.N`, `save.N`; then `write`, and `keep` for the past case. A usual job with two rounds is 11 calls one after another. A repeat of a step reads its kept result.

**When something does not answer.**

| What fails | What happens |
|---|---|
| A worker dies or passes its time limit | Up to 4 more tries, a few seconds apart |
| Another service is down (sign-in, table, index) | Up to 10 more tries, at most 60 seconds apart. That is up to 7 minutes, and about half of it on average, because Step Functions picks each pause at random below the limit |
| It is down for longer | The job fails. The alarm rings, the person may start again |
| Only the past case cannot be saved | The answer stands. `keep` has its own tries; then the alarm rings, and the next question finds no hint |
| A result cannot be saved after the models were paid | Each new try pays them again, up to 11 times. Each lost attempt is counted on the person's day and on the shared day, but not in the job's own figure. If the books are down too, only the log has it |

| Rule | How | Where |
|---|---|---|
| A result is kept once | A create-only write under `<job>.<step>`; the first one wins | `ledger.py` |
| Dollars count once | The step's id is a mark in the same write as the dollars | `day_budget.spend_once`, `ledger.py` |
| A late repeat never moves a job back | Each place in a job has a number. The store writes the progress only when that number rises, in the write itself (`PutOptions.rising`, in every store) | `records.py`, `store/` |
| Results above 200 KB go to S3 | `reports/long/<job>/<step>-<hash>.json`, deleted after 90 days, also after the feature is switched off | `ledger.py`, `artifacts.tf` |
| Rights come from the sign-in service, now | The groups in the token are never used. Every step, start and cancel asks anew. For looking only, the API keeps the reply for **30 seconds**, because an open page asks again and again | `access.py`, `steps.py`, `desk.py` |
| Who may read an answer | The readers of the sales data, of every document it names and of every past case it tested, all at once. They are kept with each finding when it is made. A source that cannot be looked up is open to nobody | `rounds.py`, `step.py` |
| One version of the data | `start` copies the names file of the warehouse (it says which version of the numbers to read, ADR-0050) and the forecast store to `reports/long/<job>/`. Every step reads those copies; a fresh worker fetches them. The metric definitions, and the promotions and data notes, are compared by hash before each step. **Not in it:** the knowledge graph and the ranking inside the document index | `data.py`, `steps.py` |
| An answer says what it was made on | "Made on data complete to ...", in the text | `answer.py` |
| Another person's job | The same 404 as a made-up id | `desk.py` |
| Who sees a job | Only who asked for it | `desk.py` |

**The limits of one job** (`skills/investigate-a-change/long.yaml`): $0.05, 60 model calls, 8 rounds, 3 rounds with nothing new, 24 hours, 5 jobs a day and one running job for each person. A step may pass the dollar cap by the calls already running. What a worker spent before it died, without keeping a result, is not in the books: nobody can know it. The same holds for the second of two live attempts of one step, and for the one embedding that saves a past case (its question, well under a thousandth of a cent).

**When the answer fails its checks,** the job fails, nobody sees it, and the alarm rings. There is one exception, by code: the check also reads number words, so a data note titled "... on one or two days a month" failed a correct answer. The exact quoted titles of the cited notes are left out of a second check, and nothing else is.

**What is checked.** The whole text as a person reads it, with the sentences that code adds: the data's last day, the clearest part, and the past cases.

**When no part explains it.** The answer says "No part that was measured explains the change by itself" when no part stands out. The text is then written without the splits inside a part that holds under 10% of the change or moved against it. They stay on the page under "What was found".

**Past cases.** Saved only for an answer that passed its checks, only when a part stood out, and never when missing data could look like a part. Each carries its readers, its metric and an end date 180 days later. The search filters by readers and metric inside S3 Vectors; then code reads the case from the store and checks its readers again. No text of a case enters a prompt or a query: code looks up the part in today's data first. An answer that used a case is open only to people who may read the case too. A person can delete one case, and an operator can delete one by its id ([runbook](../runbooks/long_investigations.md)). "Forget everything" deletes all of the person's cases, also while the feature is off. It also leaves a mark with the time, for a person who has a long job or a case: a job asked before it and still running keeps its answer but leaves no case. Rows in the index whose case is gone or expired are deleted by the next search that meets them, and take no other case's place.

**Proof on dev, 28 Dec 2026.** Two jobs with the same question, both right, $0.0027 each. The page was left while the first one ran.
The database did not know the new function yet, so that job failed ten tries of one step, in three minutes. The repair came just in time: the next try, the last one allowed, went through, and the job went on by itself.
While it ran, the sales pipeline put a new data version live. The first job finished on the version it started with; the second used the new one.
The second took 12 seconds and looked first at what the first had found. The quick investigation took 22, with the graph just waking up.

**Proof, offline.**

| Claim | How it was tested |
|---|---|
| A worker is stopped halfway and the job still finishes | Two jobs make 61 writes in their steps. The worker was stopped before each one and after each one, once per run: 122 runs. Every run ended with the same stored records, files, cases and dollars (`tests/agents/investigation/test_long_crash.py`) |
| A lost reply, a step that comes twice, a step that comes late | The same comparison for every step (same file), and once on the DynamoDB and S3 code with a mock of AWS (`moto`) |
| A step is stopped four times, or on its last try too; two attempts of one step are alive at once | Each of the seven steps, by a kill and by a time-out: the last try ends in the same records, or the job ends in order. Two live attempts give one result (same file) |
| New data changes nothing in a running job | The next version of the sales, with every reseller sale doubled, goes live before each kind of step: the answer stays word for word the same, and the next job gives the new numbers. The same with a new worker, an hour and new data at every step (`tests/agents/investigation/test_long_ends.py`) |
| An answer is not lost | A sign-in service or a search index that is down (same file) |
| Nobody reads more than their sources allow | A document that is gone, a right that is lost, a past case whose test failed (`tests/agents/investigation/test_long_readers.py`) |
| A person without access never sees a past case | Find, use in an answer, show, open by id, and a right lost after the case was kept or in the middle of a job (`tests/agents/investigation/test_long_cases.py`) |
| Off means off | No route, no change of the environment, no resource, and the service loads no module of it. Two things stay. One rule deletes old files. "Forget everything" looks for the person's long jobs and past cases: it deletes the cases and leaves its mark only when there is one of either, and stores nothing else (`tests/agents/investigation/test_long_ends.py`, `tests/agents/investigation/test_long_routes.py`, `infra/modules/app/tests/long_investigation.tftest.hcl`) |

**Measured with real models** (28 Dec 2026, DeepSeek V3.2 and Titan embeddings on Amazon Bedrock, whole jobs on a laptop, stores in memory, no forecast store). 13 development questions, one run of the version described here: `eval/results/long_investigation_eval_no_approval_2026-12-28.json`. One worker was stopped in every job.

| Measured | Number |
|---|---|
| Jobs that reached an answer that passed its checks | 13 of 13. No person judged them |
| Labelled right by the investigation eval's own code | 12 of 12 (one question has no label). Three runs of the version before: 12, 12 and 11 of 12 |
| Cost of a job | $0.0024 on average, $0.0117 at most; $0.0136 at most in an earlier run |
| Dollars in the books against dollars at the models | the same in every job |
| Paid again after the lost reply | nothing |
| Time to the answer | 3 seconds in the middle, 17 at most, without the starts of Lambda and Step Functions |
| Rounds | 2 for eleven questions; 1 for the question about a percentage; 6 for the one where no part stands out |
| Spent on this page's measurements | $0.18 |

One more run of the version before was labelled 0 of 12. The answer then began a sentence with "Made on" and today's date, and the label knows no such date. The date went out of the text; the label was not changed. The 11 of 12 came from a percent inside one product group (Caps). It was right by a check with SQL, but it explained nothing, and such lines are no longer told as an explanation. The label counts a driver as found when a table shows it, so "right" does not mean the text names it. The quick investigation already answers these questions right, so the label is no news about quality. The run shows that jobs end, and what they cost.

**Similarity** (Titan, 512 numbers, three groups of four pairs written for this test): the same question in other words 0.90 to 0.98; the same metric for another place or month 0.47 to 0.86; another question 0.21 to 0.32. The limit is 0.6, set before the first run. So it finds the same question, drops the unrelated ones, and lets most of the middle group in.

**Idle cost:** about $0.30 a month: the one alarm reads three metrics. Step Functions bills each state change, and a waiting job makes none. The price of the state changes of one job is not in the table above: it was not measured.

**Decided here, small:** the steps run from the chat's zip, as the report function does, because the service image has no runtime for events.

</details>
