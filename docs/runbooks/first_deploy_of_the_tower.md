# Runbook: the first deploy of the Sales Control Tower

The owner's steps, in order: first dev, then the improvement team's GitHub half, then the right that a promote to
prod needs. Each step has its command and what to expect.

**State today (29 Dec 2026):** none of these steps has been done. The counts come from Terraform plans on this
computer, against a stand-in for AWS. The real plan may show more changes, if dev differs from `main`.

```mermaid
flowchart LR
    A[1. Offline checks] --> B[2. Jira secret]
    B --> C[3. Improvement team: name the repository]
    C --> D[4. Push to main: deploy to dev]
    D --> E[5. One case on dev]
    E --> F[6. GitHub: variable and pull requests]
    F --> G[7. Bootstrap: the release gate's right]
    G --> H[8. Promote to prod, the tower still off]
```

```bash
export AWS_PROFILE=agentic AWS_REGION=ap-south-1 PYTHONIOENCODING=utf-8 PYTHONUTF8=1 MSYS_NO_PATHCONV=1
PY=.venv/Scripts/python.exe                 # this repo's virtual environment
TF=~/tools/terraform-1.17.3/terraform.exe   # prod_and_deploys.md, step 1
```

## What the deploy adds to dev

**55 resources to add, none to delete** (57 with step 3).

| Part | Resources | What it is |
|---|---|---|
| Control tower | 30 | One Lambda, one state machine, the rule on "new sales data", 14 API routes, one alarm, roles and rights |
| Improvement team | 12 | One Lambda, one state machine, a weekly schedule, two alarms, roles and rights |
| Nightly feedback file | 7 | One small Lambda and its schedule, 00:20 UTC |
| Tickets server | 6 | One Lambda with an address of its own that asks for an AWS signature |

**What changes in place:** the sign-in service gets the scope `review.request.tower`, the existing functions get new
settings and code, and feedback files are deleted after 90 days.

**On prod nothing of the tower exists after a promote,** because its switches are off there: `control_tower_enabled`,
`tickets_enabled` and `improvement_enabled` in `infra/envs/prod/variables.tf`. The release still brings the new pages and
the 14 routes. They then say that the tower is switched off. The nightly feedback file is not behind a switch.

**Cost when idle:** about $0.50 a month for the alarms, and $0.40 for the Jira secret. The models of dev stop at the
product's daily budget, $0.20 for everybody together.

## The steps

1. **Check offline.** Free, no AWS.
   ```bash
   $PY -m eval.tower_eval --fake
   $PY -m eval.action_eval --fake
   $PY -m eval.release_gate --fake
   $PY -m agentic_reporting.core.release_record --check
   ```
   You should see `TOWER EVAL PASS`, four lines that start with `pass`, and `RELEASE GATE QUESTIONS PASS`. The last
   command prints nothing when the record is today's.

2. **Make the Jira secret, then check Jira.** Its shape is in [tickets_and_jira.md](tickets_and_jira.md), section 1.
   Make it in the Secrets Manager console, with the name `aref-dev-jira`. Never put the token in a file or a chat.
   ```bash
   JIRA_SECRET_ID=aref-dev-jira $PY -m agentic_reporting.agents.action.jira_check
   ```
   You should see `Jira reachable, project SCT found`. The check reads the project and changes nothing.
   Without Jira: set `jira_secret_name` to `""` in `infra/envs/dev/variables.tf`. Tickets then go to the built-in store.

3. **Name the repository for the improvement team.** Optional now; it saves a second deploy. Give
   `improvement_github_subject` its default as in [improvement_team.md](improvement_team.md), section 2, step 1.

4. **Merge to `main`.** The push deploys dev ([prod_and_deploys.md](prod_and_deploys.md), step 25).
   You should see the plan guard's line `Plan: 55 to add, <n> to change, 0 to destroy.` (57 with step 3), then
   `Apply complete!` and the smoke test's `all checks passed`. The smoke test also opens the new addresses,
   such as `/cases` and `/approvals`. `STOP` means that the plan wants to delete something: nothing was applied.

5. **Follow one case on dev.** This is the first run on real models.
   1. Sign in as an approver, open `/` and press the replay button.
   2. Watch the board until a case says "Wait for a person". Write down the seconds: they are not measured yet.
   3. Approve with one edit. You should see a ticket in Jira whose title starts with `[Replay]`.
   4. Close it in Jira with the label `cause-confirmed`, then open the case page again. It shows the outcome.
   5. Write down what the case cost: open its trace from the page.

   If a step fails: [control_tower.md](control_tower.md), section 4.

   A live look, as new sales data would start it:
   ```bash
   ARN=$($TF -chdir=infra/envs/dev output -raw tower_state_machine_arn)
   aws stepfunctions start-execution --state-machine-arn "$ARN" --name by-hand-1 \
     --input '{"go": "watch", "month": "", "run": "", "owner": "org"}'
   ```
   You should see one live case: the Reseller sales of November 2013 stop on the 29th. A second look opens no second case.

6. **Finish the improvement team's GitHub half.** [improvement_team.md](improvement_team.md), section 2, steps 3 and 4:
   the repository variable `AWS_IMPROVE_ROLE_ARN`, and the setting that lets Actions create pull requests.

7. **Before the first promote: give the deploy role the release gate's right.** The gate asks real models 34
   questions, and the role may not call a model yet. This is the only change to the bootstrap.
   ```bash
   $TF -chdir=infra/bootstrap plan -out=bootstrap.tfplan
   $TF -chdir=infra/bootstrap apply bootstrap.tfplan
   ```
   You should see `Plan: 2 to add, 0 to change, 0 to destroy.` If the plan names more, read it before you apply.
   Without this step the promote stops at the gate, before anything in prod changes.

8. **Promote, when the owner says so.** [prod_and_deploys.md](prod_and_deploys.md), steps 27 and 28. The first gate asks every
   agent, because prod's release has no record to compare with. It stops at $0.10.

## If it must go back

- **The tower only:** [control_tower.md](control_tower.md), section 5. The chat, the reports and the investigations do not depend on it.
- **The whole release:** an older release has no tower in its Terraform. Its plan would delete the new resources, and
  the plan guard stops it. So the way back on dev is a new commit with the switches off, applied by hand.

## Record

| Step | Date | What was seen |
|---|---|---|
| 2. Jira check | | |
| 4. Dev deploy: plan line, release | | |
| 5. First case: seconds, dollars, ticket | | |
| 7. Bootstrap plan line | | |
| 8. Gate scores and cost | | |
