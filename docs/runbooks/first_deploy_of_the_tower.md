# Runbook: the first deploy of the Sales Control Tower

The owner's steps, in order: first dev, then the improvement team's GitHub half, then the right that a promote to
prod needs. Each step has its command and what to expect.

**State today (29 Dec 2026):** the tower is on dev, first as release-2b7adfa and now as release-103e845, and cases have run
there on real models. What was seen is in the [record](#record) at the end. The same release is live on prod since today
([the record of that move](prod_and_deploys.md#record-the-move-of-29-dec-2026)). Not run
yet: the improvement team and its planted-fault proof. The counts below come from Terraform plans on a computer, against a
stand-in for AWS.

```mermaid
flowchart LR
    A[1. Offline checks] --> B[2. Jira secret]
    B --> C[3. Improvement team: name the repository]
    C --> D[4. Push to main: deploy to dev]
    D --> E[5. One case on dev]
    E --> F[6. GitHub: variable and pull requests]
    F --> G[7. Bootstrap: the release gate's right]
    G --> H[8. Promote to prod, in two moves]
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

**On prod nothing of the tower exists until its switches are on.** They are GitHub variables, and unset means off
([prod_and_deploys.md](prod_and_deploys.md), part H). The release still brings the new pages and
the 14 routes. They then say that the tower is switched off. The nightly feedback file is not behind a switch.
The tower's switches are on since 29 Dec 2026; the improvement team's is not.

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
   `Apply complete!`, the answer `{"status": "granted"}` of the step that lets new readers into the sales warehouse, and the smoke test's `all checks passed`. The smoke test also opens the new addresses,
   such as `/cases` and `/approvals`. `STOP` means that the plan wants to delete something: nothing was applied.

5. **Follow one case on dev.** This is the first run on real models.
   1. Sign in as an approver, open `/` and press the replay button.
   2. Watch the board until a case says "Wait for a person". Write down the seconds. The first ones are in the record.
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

7. **Before the first promote: give the deploy role the release gate's right.** Done on 29 Dec 2026. The gate asks
   real models 36 questions. Without this step the role may not call the product's two text models. This is the only change to the bootstrap.
   ```bash
   $TF -chdir=infra/bootstrap plan -out=bootstrap.tfplan
   $TF -chdir=infra/bootstrap apply bootstrap.tfplan
   ```
   You should see `Plan: 2 to add, 0 to change, 0 to destroy.`: the policy `aref-deploy-release-gate` and its attachment to
   `aref-deploy`. If the plan names more, read it before you apply.
   Without this step the promote stops at the gate, before anything in prod changes.

8. **Promote, when the owner says so.** Done on 29 Dec 2026. It takes two promotes of the same release, with GitHub variables set before each:
   [prod_and_deploys.md](prod_and_deploys.md), part H. The first gate asks every
   agent, because prod's release has no record to compare with. It stops at $0.10.

## If it must go back

- **The tower only:** [control_tower.md](control_tower.md), section 5. The chat, the reports and the investigations do not depend on it.
- **The whole release:** an older release has no tower in its Terraform. Its plan would delete the new resources, and
  the plan guard stops it. So the way back on dev is a new commit with the switches off, applied by hand.

## Record

| Step | Date | What was seen |
|---|---|---|
| 2. Jira check | | |
| 4. Dev deploy: plan line, release | 29 Dec 2026 | release-2b7adfa. The apply succeeded and the smoke test passed. |
| 5. First press of the replay button (June 2013) | 29 Dec 2026 | Failed: `WarehouseUnavailable ... access denied`. The warehouse keeps its own list of readers. The deploy added the tower's role to the setting, but only the nightly sales run writes that list. Mended by hand with the sales function's `load` step, which answered `{"status": "loaded"}`; the next run worked. Since then the deploy itself lets new readers in ([what to do](control_tower.md#4-look-at-one-case)). |
| 5. First cases: seconds, dollars, ticket | 29 Dec 2026 | Three replays, of July and September 2013. A replay of July opened 4 cases within 15 seconds. An investigation took 5 to 9 seconds with all four specialists. The forecast team's agent answered over A2A in 40 to 77 seconds. One ticket was approved with an edit and opened in Jira in 7 seconds. Closed in Jira with the label `cause-confirmed`, the case showed "The cause was confirmed". The models cost about $0.0016 for one case. A second ticket was approved as it was, and one proposed ticket was rejected: nothing was sent. |
| 5. The words of the tickets | 29 Dec 2026 | Five were read, and four said something untrue about a part of the change. Code writes that sentence now ([ADR-0055](../adr/0055-one-action-behind-an-approval.md)). |
| 5. What the page did | 29 Dec 2026 | Three faults. After a reload, a signed-in person saw a visitor's answers. The page asked about four times a second, the front door takes two, so healthy runs showed "The connection dropped". A finished case said "prompt version not shown". All three are mended in the next release. |
| 4. Second dev deploy | 29 Dec 2026 | release-ce5c13a. `Plan: 0 to add, 16 to change, 0 to destroy.` The new step answered `{"status": "granted"}`. The first try of the job stopped later, at the load of the knowledge graph (`502: Bad Gateway` from the graph database); the same job passed when it was run again. |
| 5. June 2013 on dev, with the new words | 29 Dec 2026 | One replay opened 5 cases within 10 seconds. The biggest: all products, forecast 11,505 units, sold 9,662, 16.02% under. It waited for a person 57 seconds after the press: investigation 7 seconds, the forecast team's agent about 30. Four tickets were drafted and each sentence about a part was checked against its case: all true. One case closed with no ticket, because nothing stood out. The page sent 68 requests in 87 seconds and none was refused. An approval with an edit opened its ticket in Jira in 5 seconds. A rejection with the new reason "A fact is wrong" was kept. A reload and a ticket's link both showed the signed-in person's cases. The models cost $0.0017 to $0.0042 for one case, about $0.013 for the run. |
| The release gate, by hand, against dev's release | 29 Dec 2026 | release-ce5c13a on the real models, for $0.012. Sales chat 12 of 12, investigation 7 of 7, demand agent 6 of 6, report 4 of 4. Action 6 of 7, under its pass mark of 0.90, so the gate **refused** the release. In that case the model wrote two opening sentences where one was allowed, twice; code's own text was used, and the ticket was right. On all 21 action cases the model passed 17. The prompt said "at most 1"; it now says "exactly one short sentence", and the model passed 21 of 21, in two runs. |
| The release gate again, and the new prompt on dev | 29 Dec 2026 | release-d6859a0, the release with the reworded prompt. On dev a June 2013 replay drafted four tickets: each opening was one sentence with the right units, and each sentence by code was true. The gate, by hand on the real models: action 7 of 7, demand agent 6 of 6, investigation 7 of 7, report 4 of 4, sales chat 12 of 12. **Passed**, for $0.0011: 36 of 42 replies were read back from the first run. The warm-up link was pressed once: 22 seconds to the first waiting case and 49 seconds for all five, with the forecast team's verdicts of that day reused. |
| What the gate still needs before a promote | 29 Dec 2026 | The first try stopped before any model call: `DOC_INDEX_BUCKET is not set`. The gate's document questions read dev's document index. **Changed since:** the promote workflow now names that index. The deploy role needs no new right for it: each deploy to dev fills and searches the same index with the same embeddings model, and a test compares the role's policies with what the gate does. Step 7, the right to ask the two text models, was applied later the same day. Offline, all questions passed with only the packages that the workflow installs. |
| Not run yet | | The improvement team and its planted-fault proof. The nightly feedback file has not been seen to run. |
| 7 and 8. The gate's right, and the promote to prod | 29 Dec 2026 | release-103e845, live on prod. Plan lines, gate and checks are in [the record of the move](prod_and_deploys.md#record-the-move-of-29-dec-2026). |
