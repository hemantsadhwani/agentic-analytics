# Runbook: long investigations and past cases (ADR-0049)

How to switch long investigations on, watch one, stop a stuck one, delete a past case, and switch it
all off. Profile `agentic`, ap-south-1. `<env>` is `dev` or `prod`; every name starts with `aref-<env>`.

**State today:** switched on in dev on 28 Dec 2026, and on prod on 29 Dec 2026 ([the record](prod_and_deploys.md#record-the-move-of-29-dec-2026)).

```bash
export AWS_PROFILE=agentic AWS_REGION=ap-south-1 MSYS_NO_PATHCONV=1
TF=terraform          # 1.11+
```

## 1. Switch it on

`long_investigations_enabled` is `true` in dev. In prod its default is `false`, and a GitHub variable sets it to `true` since 29 Dec 2026. Off, one thing exists: a rule on the artifacts bucket that
deletes files under `reports/long/` after 90 days.

**No new permission is needed.** The right to ask the user pool for a person's groups (`AskWhoAPersonIs`) was
applied on 28 Dec 2026 with the workload boundary. `tests/agents/investigation/test_long_infra.py` compares every right this
feature asks for with the boundary.

**1. Make the empty index of the past cases.** It lives in the same S3 Vectors bucket as the documents.

```bash
python infra/document_index.py cases --env <env>        # "created index cases-..." or "... is there"
```

**2. Set the switch.** On dev: `long_investigations_enabled` in `infra/envs/dev/variables.tf`, default `true`, then release as
usual. On prod: the GitHub variable `PROD_LONG_INVESTIGATIONS`, then a promote of the same release
([the order](prod_and_deploys.md), part H).
Sign-in and the service image must be on: without either, nothing is created. The plan should add about 18 resources and delete none.

**3. The new function must be let into the sales database.** Only when `sales_warehouse` is `load` or `read`. Aurora DSQL
keeps its own list of the AWS roles that may read. Since 29 Dec 2026 each deploy and each promote adds the new ones itself, in
the step "Let every function that reads the sales warehouse sign in to it". You should see `{"status": "granted"}`. By hand,
safe to repeat:

```bash
aws lambda invoke --function-name aref-<env>-sales --cli-binary-format raw-in-base64-out \
  --payload '{"step":"grant"}' /dev/stdout
```

The answer to "what do you remember?" names a person's past cases when there are any.

## 2. Check it after the deploy

Every investigation starts quick, and the page offers the long one only under a quick one that stopped at a
limit. To check without one, start a job by hand from the browser of a signed-in person, or with their token:
`POST /api/me/long` and `{"question": "Why did Bikes sales in Europe fall in June 2012?"}`.

1. Open `/long`. The job is in the list.
2. Close the page. Open it again after a minute: the rounds are there, or the answer.
3. Ask the same question again. The answer says that a similar past case was looked at.
4. New data: run the sales pipeline with a new file while a job is at work. The job ends as `Done`.

## 3. What exists when it is on

| Resource | Name | What it is for |
|---|---|---|
| State machine | `aref-<env>-long` (Standard) | The order of the steps and the retries. Its file is `long_investigation.asl.json.tftpl`. |
| Lambda | `aref-<env>-long` | Every step. The chat's own package with another handler. |
| Routes | `/api/me/long*`, `/api/me/cases*` | Signed-in people only. |
| State table | kinds `long_job`, `long_step`, `past_case`, `my_case` and a few small ones | The job, each step's result once, the cases. Rows end by themselves. |
| S3 prefix | `s3://aref-<env>-artifacts-<account>/reports/long/` | Each job's copy of its two data files, and results above 200 KB. Deleted after 90 days; the bucket keeps the old version 30 more days. |
| Index | `cases-*` in `aref-<env>-vectors-<account>` | One vector for each past case, with its readers and its metric. |
| Alarm | `aref-<env>-long-failed` | A job failed, ran out of time, or was aborted. |

The limits of one job are in `skills/investigate-a-change/long.yaml`: $0.05, 60 model calls, 8 rounds, three
rounds with nothing new, 24 hours, 5 jobs a day for one person. Change them there, not in Terraform. Only the
hours have a second place: `long_running` in `long_investigation.tf` must be longer (a test compares them).

## 4. Look at one job

The page shows a job id after `/long/`. The state machine's run has the same name.

```bash
ARN=$($TF -chdir=infra/envs/<env> output -raw long_state_machine_arn)
aws stepfunctions list-executions --state-machine-arn "$ARN" --status-filter RUNNING --query 'executions[].name'
aws stepfunctions get-execution-history --execution-arn "${ARN/stateMachine/execution}:<job id>" \
  --reverse-order --max-items 20 --query 'events[].[timestamp,type]' --output text
aws logs tail /aws/lambda/aref-<env>-long --since 1h --filter-pattern '"<job id>"'
```

Each step writes one log line, `long_step`: the job, the step, the round, the time, and the error's name.

| What you see | What it means | What to do |
|---|---|---|
| `WarehouseUnavailable`, "Cannot assign requested address" | The database does not know this function yet. The network words hide it: they come from the second address that was tried. | Section 1, step 3. A job that still retries (about 3 minutes) then goes on by itself; an older one has failed and must be asked again. |
| `CheckFailed` | The written answer had a number the checker could not match. Nobody saw it. The line before it names the number. | Read the line. It is a bug or a new kind of wording. |
| `stopped`, "A new release changed ..." | A release changed what a metric means, or a promotion or data note, while the job ran. New sales data never does this. | The person asks again. |
| `stopped`, rights lost | The person may no longer read the data. | Nothing. This is the rule working. |
| The run `FAILED` with `PastCaseNotKept` | The answer stands. Only its past case could not be saved, after 7 minutes of tries. | Look at S3 Vectors. A later question finds no hint; nothing else is lost. |
| `failed`, "It stopped and never came back" | No progress for an hour. | The person starts it again; that also frees the lock. |
| 409 when starting | The person already has a running job. | Open it or stop it. |

**Stop a job that is not yours** (an operator, when it must end now):

```bash
aws stepfunctions stop-execution --execution-arn "${ARN/stateMachine/execution}:<job id>"
```

This rings the alarm. The page shows the job as running for up to an hour, then as failed. The person can start again.

**Stop all model work at once:** `api_enabled = false` pauses the whole product. Running jobs stop at their
next step.

## 5. Past cases

- A person sees and deletes their own cases on `/long`, or with `DELETE /api/me/cases/<id>`.
- Saying "forget everything" in the signed-in chat deletes all cases that came from that person. It works
  while long investigations are off too. A job asked before it and still running leaves no case.
- **Delete a case that is not yours** (an operator, when it must go now). The id is the id of its job:

  ```bash
  python infra/document_index.py forget-case --env <env> --id <case id>     # "deleted the past case ..."
  ```
- A case ends by itself 180 days after its answer.
- A person who leaves a group stops seeing that group's cases and answers within 30 seconds. From that
  moment on they can start or decide nothing. They can still stop their own job, and a running one ends by
  itself at its next step. Nothing must be run.

## 6. Switch it off

Set `long_investigations_enabled = false` (on prod: unset `PROD_LONG_INVESTIGATIONS`). Then the plan wants to delete the resources, and the plan guard
refuses deletes in a deploy. So go in two steps:

1. **At once, no deletes:** `aws lambda put-function-concurrency --function-name aref-<env>-long
   --reserved-concurrent-executions 0`. Running jobs fail after their retries. Undo it with
   `delete-function-concurrency`.
2. **For good:** the owner runs the plan and the apply for that environment by hand, and reads the list of
   deletes first. It holds only `long` resources. The state table and the case index stay. The files in
   `reports/long/` still end after 90 days: that rule is always there.

The quick investigation, the chat and the reports do not depend on any of this.

## 7. Cost

- **Idle: about $0.30 a month.** That is the one alarm: it reads three metrics, $0.10 each. The state machine, the function, the routes and an
  almost empty index cost nothing while nobody uses them.
- **One job:** the measured model cost is in [ADR-0049](../adr/0049-long-investigations-and-past-cases.md).
  Step Functions adds about 25 state changes for two rounds, $0.0006 at $0.000025 each. The hard limit is $0.05, and calls already running when it is reached can go a little over.
- Each person has $0.10 a day for everything they ask (`web_daily_usd_per_user`), and everybody shares the one daily cap of the product.
