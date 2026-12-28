# Plan: long investigations on Step Functions, and recall of past cases

**Size:** risky (sign-in, money, personal records, infrastructure)
**Date:** 2026-12-28
**Status:** approved by the owner as release 7. Decision page: [ADR-0049](../adr/0049-long-investigations-and-past-cases.md).

## Goal
A signed-in person starts a long investigation, closes the page, and comes back to a checked answer that waits for an approver. A worker that dies loses one step. A finished case helps the next question, and only people who may read its data can ever see it.

## Assumptions
- "Existing image" means the files the service image and the chat zip both hold. The steps run from the zip, as the report Lambda does: a step is an event, and the image has no Lambda runtime for events.
- "Sends twice" covers the two things sent: the start of the job and the reply to its task token. The product sends no e-mail.
- A job that waits for an approver is not a running job. The person may start another one.
- Sales data is open to everybody signed in today. The rule is a setting, so a narrower one needs no code.

## Changes
| Where | What |
|---|---|
| `agentic_reporting/long_investigation/` | The job: records, step ledger, access check, data version, the steps, the handler, the desk behind the API, past cases |
| `skills/investigate-a-change/long.yaml` | The limits of one long job |
| `agentic_reporting/investigate/graph.py`, `investigator.py` | One function split out, one optional field. The quick path answers the same |
| `agentic_reporting/day_budget.py` | A charge that counts once for each step id |
| `agentic_reporting/routes/long.py`, `session.py`, `web_api.py`, `service.py` | The routes; "forget everything" deletes the person's cases |
| `infra/modules/app/long_investigation.tf`, `long_investigation.asl.json.tftpl` | State machine, function, roles, log group, alarm, routes. Off by default |
| `infra/bootstrap/boundary.json.tftpl`, `infra/document_index.py` | Rights the owner applies; the case index |
| `web/src/screens/LongInvestigations.tsx` | Start, progress, approve. Hidden when off |
| `eval/state_machine.py`, `eval/long_investigation_eval.py` | A local interpreter of the deployed definition; the real-model run |

## Reuse
- `investigate.prepare`, `code_first`, `planner`, `agents`, `checker` and `writer` do the work. The long job only decides when.
- `store` keeps every record. `approval.check_decision` is the sign-off rule. `blobs` holds large results.
- `doc_search.EVERYONE` and the S3 Vectors call shapes of `doc_index` and `vectors_memory`.

## Proof
- `pytest tests/test_long_*.py`: a kill before and after every write and at every step boundary gives the same job, once.
- The same tests drive `infra/modules/app/long_investigation.asl.json.tftpl`, the file Terraform deploys.
- `terraform -chdir=infra/modules/app test`: off creates nothing; on, no right is wider than listed.
- `python -m eval.long_investigation_eval` on development questions, under $1.20.

## Out of scope
- A deploy, and any AWS resource.
- The quick investigation, its limits and its public page.
- Feedback buttons and the learning loop.

## Not now
- An e-mail to approvers.
- Uploaded documents as evidence. Agents read the product's own promotions and data notes. When one of those
  is restricted, it is used for a person who may read it, and the answer is then open to its readers only.

## Rollback
Set `long_investigations_enabled = false` and deploy. The quick path never depended on it. The plan guard refuses to delete the resources, so the runbook gives the order.

---

## Record (filled in at the end)

**What changed.** A long investigation is a job of short steps with fixed ids, driven by one state machine definition that the tests run too. Approved findings become past cases, open only to readers of their data. The page, the routes and the infrastructure exist and are off.

**Why.** The quick investigation is lost with its request, and the product forgot what it found.

**Proof.** All offline, except the last line.

- Two jobs make 69 writes in their steps. A worker was stopped before and after each one: 138 runs, the same stored result every time.
- A person without access was refused on every way to a past case: find, use, show, open by id, and after a right was lost.
- `terraform test`: 63 passed; off adds one rule that deletes old files, and nothing else. `vitest`: 188 passed.
- Real models, 13 development questions, one worker stopped in every job: 13 reached a checked answer, $0.0021 on average. The test program approved them all itself. The label called 12 of 12 right. $0.15 spent in all.

**Different from the plan.**

- `states:SendTaskSuccess` can only be allowed on `*`. A guard test refuses that until a person accepts it, and this work does not change that test. So the line is in the runbook, not in the boundary file.
- The real-model run found two faults, both fixed: a number word in a quoted note title failed a right answer, and an answer written by code did not name the part it had found.

**After an independent review (28 Dec 2026).** The design against crashes held. These were real mistakes, now fixed, each with a test:

- An approved answer was thrown away when the data changed or the product was paused during the wait.
- "Forget everything" missed a job that was not done yet, and did nothing while the feature was off.
- The service loaded the whole feature at every cold start, also when it was off.
- A job whose wake-up failed waited to its end, and a short outage failed a job for good, even an approved one.
- The readers of an answer could widen when a source was gone. A late step could move a job back.
- The version of the data did not cover the promotions and data notes.

Three choices are left to the owner, in the decision page.

**Not run.** Nothing ran on AWS except the model calls. The interpreter is not Step Functions. The rights were checked against the policy files, not against IAM.

---

## Changed after the owner's review, 28 Dec 2026

**What changed.**

- No approval. The job ends with its answer. The wait, the task token, the approvers' list and the code that finished a job without Step Functions are gone.
- New data never stops a job: it copies its two data files at the start. Before, it stopped and said "start it again".
- The safety stop is 24 hours, not 6.
- The page has no question box of its own. A quick investigation that stopped at a limit offers "Continue as a long investigation".

**Why.** The owner's words: a wait for an approver "looks weird in running chat", and data updates "should have a strategy, blue green types". The 6 hours had no reason behind them.

**Proof.** 4,850 Python tests passed, 193 page tests, `terraform test` of this feature 8 of 8. Two jobs make 61 writes; a worker was stopped before and after each: 122 runs, the same result. New sales data went live before each kind of step: the answer stayed the same word for word. Real models, 13 development questions: 13 reached a checked answer, 12 of 12 labelled right, $0.0315.

**Not run.** Nothing ran on AWS except the model calls.
