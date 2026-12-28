# Runbook: long investigations and past cases (ADR-0049)

How to switch long investigations on, watch one, free a stuck one, delete a past case, and switch it
all off. Profile `agentic`, ap-south-1. `<env>` is `dev` or `prod`; every name starts with `aref-<env>`.

**State today:** built and tested offline, not deployed. No line below has been applied.

```bash
export AWS_PROFILE=agentic AWS_REGION=ap-south-1 MSYS_NO_PATHCONV=1
TF=terraform          # 1.11+
```

## 1. Before switching on: the owner applies

`long_investigations_enabled` defaults to `false`. Merging the code then changes one thing in a deploy: a
rule on the artifacts bucket that deletes files under `reports/long/` after 90 days. Four steps come first, in this order. Only the owner does them, never a workflow.

**1. Accept one right that has no resource to name.** A paused job waits for a task token: a long secret
that Step Functions gives to one waiting step. The code answers it when an approver clicks. AWS gives that
action no resource, so the policy must say `"Resource": "*"`. A test
(`test_policy_never_writes_to_star_without_a_condition`) refuses every such line until a person lists it by
hand. So the line is **not** in `boundary.json.tftpl` yet. To accept it, make both changes in one commit:

- In `infra/bootstrap/boundary.json.tftpl`, after the statement `StartAppRuns`:

  ```json
  {
    "Sid": "AnswerTaskTokens",
    "Effect": "Allow",
    "Action": "states:SendTaskSuccess",
    "Resource": "*"
  },
  ```
- In `tests/test_deploy_pipeline.py`, add `"states:SendTaskSuccess"` to `NO_RESOURCE_WRITES`, with the reason:
  the token itself limits the right; without a token, the action does nothing.
- In `tests/test_long_infra.py`, the test of the boundary then expects no missing action: change its last
  set to `set()`.

What it allows: a role of this product may finish a waiting step when it holds that step's token. The
tokens are only in the product's own state table. What it does not allow: starting, stopping or reading any
state machine.

Without this line the job cannot be woken by a click. The API then does the last steps itself, so the
approval still counts. But the run of the state machine stays open until its waiting time ends, and each
approval writes a warning in the log. So apply it before the switch.

**2. Apply the bootstrap.** The file also has a new statement, `AskWhoAPersonIs`: the step function and the
chat may ask the product's own user pool for a person's groups (`cognito-idp:AdminGetUser`,
`cognito-idp:AdminListGroupsForUser`, only on a pool tagged `project = agentic-ref`).

```bash
$TF -chdir=infra/bootstrap plan -out=boot.tfplan        # expect: 1 to change (the boundary), and see below
$TF -chdir=infra/bootstrap apply boot.tfplan
```

**The bootstrap files carry the rights of five features at once** (sales pipeline, long investigations,
secrets, sales warehouse, document screening). One plan shows all that is not applied yet: at most **8 to add
(`aref-deploy-sales`, `aref-deploy-secrets`, `aref-deploy-warehouse` and `aref-deploy-malware-scan`, each with its
attachment), 1 to change (the workload boundary), 0 to destroy**. It is less when some of them are there already.
Applying it for one feature gives the rights of the others too. They do nothing while those features are off.
Stop if it shows anything else.

**3. Make the empty index of the past cases.** It lives in the same S3 Vectors bucket as the documents.

```bash
python infra/document_index.py cases --env <env>        # "created index cases-..." or "... is there"
```

**4. Set the switch** in `infra/envs/<env>/variables.tf`: `long_investigations_enabled` default `true`.
Sign-in and the service image must be on: without either, nothing is created. Then release as usual. The plan should add about 18 resources and delete none.

The answer to "what do you remember?" (`agentic_reporting/session.py`) does not mention past cases. Change it in
the same release.

## 2. Check it after the deploy

1. Sign in and open `/long`. Ask `Why did Bikes sales in Europe fall in June 2012?`.
2. Close the page. Open it again after a minute: the rounds are there.
3. When it says "Waits for an approver", sign in as an approver and approve it.
   The page says "Approved" a few seconds later. An open page of the person who asked shows it within 20 seconds.
   Then look for `could not be woken` in the log of the chat service. **If it is there, step 1 above is missing.**
4. Ask the same question again. The answer says a similar past case was used.

## 3. What exists when it is on

| Resource | Name | What it is for |
|---|---|---|
| State machine | `aref-<env>-long` (Standard) | The order of the steps, the retries, the wait. Its file is `long_investigation.asl.json.tftpl`. |
| Lambda | `aref-<env>-long` | Every step. The chat's own package with another handler. |
| Routes | `/api/me/long*`, `/api/me/cases*` | Signed-in people only. |
| State table | kinds `long_job`, `long_step`, `past_case`, `my_case` and a few small ones | The job, each step's result once, the cases. Rows end by themselves. |
| S3 prefix | `s3://aref-<env>-artifacts-<account>/reports/long/` | Results above 200 KB. Deleted after 90 days; the bucket keeps the old version 30 more days. |
| Index | `cases-*` in `aref-<env>-vectors-<account>` | One vector for each past case, with its readers and its metric. |
| Alarm | `aref-<env>-long-failed` | A job failed, ran out of time, or was aborted. |

The limits of one job are in `skills/investigate-a-change/long.yaml`: $0.05, 60 model calls, 8 rounds, three
rounds with nothing new, 6 hours, 5 jobs a day for one person. Change them there, not in Terraform.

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
| `CheckFailed` | The written answer had a number the checker could not match. Nobody was asked to approve it. The line before it names the number. | Read the line. It is a bug or a new kind of wording. |
| `stopped`, "The data changed" | A new data version came while the job ran. It never mixes two versions. | The person asks again. |
| `stopped`, rights lost | The person may no longer read the data. | Nothing. This is the rule working. |
| The run `FAILED` with `PastCaseNotKept` | The answer is approved. Only its past case could not be saved, after 7 minutes of tries. | Look at S3 Vectors. The next look at the job, 10 minutes later, tries again by itself. |
| The run `FAILED`, but the page still says "Waiting" | A service was down for longer than the tries. The answer and a decision are kept. | Nothing. Opening the job on the page finishes it, 10 minutes after the decision. |
| `could not be woken` in the chat service's log | Step Functions did not take the wake-up. The API finished the job itself. | If it repeats: is step 1 applied, is the state machine there? |
| `failed`, "It stopped and never came back" | No progress for an hour. | The person starts it again; that also frees the lock. |
| 409 when starting | The person already has a running job. | Open it or stop it. |

**Stop a job that is not yours** (an operator, when it must end now):

```bash
aws stepfunctions stop-execution --execution-arn "${ARN/stateMachine/execution}:<job id>"
```

This rings the alarm. What the page shows depends on where the job was:

- **It was running:** it shows as running for up to an hour, then as failed. The person can start again.
- **It waited for an approver:** it still waits, and nothing is lost. An approver can still approve or
  reject it; the API then does the last steps. With no decision it ends as "nobody decided in time", at the
  first look one hour after the end of its wait, or at a decision that comes too late.

**Stop all model work at once:** `api_enabled = false` pauses the whole product. Running jobs stop at their
next step.

## 5. Past cases

- A person sees and deletes their own cases on `/long`, or with `DELETE /api/me/cases/<id>`.
- Saying "forget everything" in the signed-in chat deletes all cases that came from that person. It works
  while long investigations are off too. A job asked before it, still running or waiting, leaves no case.
- **Delete a case that is not yours** (an operator, when it must go now). The id is the id of its job:

  ```bash
  python infra/document_index.py forget-case --env <env> --id <case id>     # "deleted the past case ..."
  ```
- A case ends by itself 180 days after its approval.
- A person who leaves a group stops seeing that group's cases and answers within 30 seconds. From that
  moment on they can start or decide nothing. They can still stop their own job, and a running one ends by
  itself at its next step. Nothing must be run.

## 6. Switch it off

Set `long_investigations_enabled = false`. Then the plan wants to delete the resources, and the plan guard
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
  almost empty index cost nothing while nobody uses them. A job that waits costs nothing: no machine runs.
- **One job:** the measured model cost is in [ADR-0049](../adr/0049-long-investigations-and-past-cases.md).
  The hard limit is $0.05, and calls already running when it is reached can go a little over.
- Each person has $0.10 a day for everything they ask (`web_daily_usd_per_user`), and everybody shares the one daily cap of the product.
