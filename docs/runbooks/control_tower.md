# Runbook: the Sales Control Tower (ADR-0053)

How to switch the tower on, prepare a demo, look at a case that failed, and switch it off. Profile `agentic`,
ap-south-1. `<env>` is `dev` or `prod`; every name starts with `aref-<env>`.

**State today (29 Dec 2026):** the switch is on for dev and for prod, on both since today. What was seen:
[on dev](first_deploy_of_the_tower.md#record), [on prod](prod_and_deploys.md#record-the-move-of-29-dec-2026). The owner's steps for the first deploy: [first_deploy_of_the_tower.md](first_deploy_of_the_tower.md).
How a case moves through the code: [start here](../guide/start_here.md).

```bash
export AWS_PROFILE=agentic AWS_REGION=ap-south-1 MSYS_NO_PATHCONV=1
TF=terraform          # 1.11+
```

## 1. Switch it on

On dev: `control_tower_enabled` in `infra/envs/dev/variables.tf`. On prod: the GitHub variable `PROD_CONTROL_TOWER`, then a
promote of the same release ([the order](prod_and_deploys.md), part H). Sign-in and the service image must be on: without
either, nothing is created. The live trigger also needs the sales pipeline. Without it only the replay button
starts a run. No new permission is needed: `tests/workflows/tower/test_tower_infra.py` compares the rights
with the workload boundary.

Off, the 14 routes still exist. The replay button then answers "The control tower is switched off here."

## 2. What exists when it is on

| Resource | Name | What it is for |
|---|---|---|
| State machine | `aref-<env>-tower` (Standard) | The order of the steps and the retries. Its file is `tower.asl.json.tftpl`. |
| Lambda | `aref-<env>-tower` | Every step. The chat's own package with another handler. |
| EventBridge rule | `aref-<env>-tower-new-sales` | A good run of the sales pipeline starts one look at the newest closed month. |
| State table | kinds `tower_case`, `tower_case_owner`, the board's rows and the ledger's steps | Replay cases end after 7 days. Live cases stay. |
| S3 prefix | `reports/long/C-*` in the artifacts bucket | A step's result above 200 KB. Deleted after 90 days. |
| Routes | 14, each named in `tower.tf` | The page's reads and decisions. They exist also while the tower is off. |
| Alarm | `aref-<env>-tower-failed` | A run failed, ran out of time, or was aborted. |

Names of the runs: `r-...` is a replay's look at a month. `<case id>-first` carries a case to "waiting for a
person". `<case id>-act-<number>` opens the ticket after a yes.

## 3. Before a demo

1. Sign in as an approver, open the control room (`/`) and press **Warm up before a demo**. It sends
   `POST /api/tower/warmup`, which wakes the graph database and the demand agent, and starts one replay.
2. Wait until a case says "Wait for a person". On dev the cases opened within 15 seconds. An investigation then took 5 to 9
   seconds, and the forecast team's agent 40 to 77 seconds.
3. Press the replay button when you show it. Your prepared case stays usable until a case of the new run waits.

Each press takes the next month in turn: June, July, September 2013. June opens five cases. The turn is remembered for
one hour, so a new sitting starts with June. The warm-up uses up no turn: your first press replays the month it prepared.

**Caps.** $0.20 a day for all visitors together, $0.20 a day for each signed-in person, three presses in a minute, and the
product's own daily budget above them. On dev that budget is also $0.20 for everybody together.

## 4. Look at one case

The case holds its trace id: all its steps are one trace ([how to read one](observability.md), section 3).

```bash
ARN=$($TF -chdir=infra/envs/<env> output -raw tower_state_machine_arn)
aws stepfunctions list-executions --state-machine-arn "$ARN" --status-filter FAILED --query 'executions[].name'
aws stepfunctions get-execution-history --execution-arn "${ARN/stateMachine/execution}:<case id>-first" \
  --reverse-order --max-items 20 --query 'events[].[timestamp,type]' --output text
aws logs tail /aws/lambda/aref-<env>-tower --since 1h --filter-pattern '"<case id>"'
```

Each step writes one log line, `tower_step`: the case, the step, the time, and the error's name.

| What you see | What it means | What to do |
|---|---|---|
| Closed as `stopped_by_limit` | A day's cap or the kill switch stopped it before the agents started. The first row says which. | For a cap, wait until 00:00 UTC. Nothing is broken, and the alarm does not ring. |
| Closed as `failed` | A step failed three times. The alarm rings. | Read the log line. Press replay for a new case. |
| `WarehouseUnavailable ... access denied` in the log, and no case opens | The function's role is not on the sales warehouse's own list of readers. The deploy adds new readers after the apply, in the step "Let every function that reads the sales warehouse sign in to it". | Read that step of the last deploy. By hand, safe to repeat: the command below the table. Then press replay again. |
| "The demand agent did not answer" | The review took over three minutes, or that agent is down. The case went on without it. | [Its runbook](demand_agent.md). |
| "The ticket could not be opened yet" | The yes is kept: the case shows it (`yes_kept`). | After two minutes any approver sends the same decision again (for a replay case, its owner). No second ticket, no second audit row. |
| No live case after a sales run | The newest month had nothing new to say, or its case is open already. | Nothing. One series and month gives one live case. |

Let every reader into the sales warehouse. It changes no data:

```bash
aws lambda invoke --function-name aref-<env>-sales --cli-binary-format raw-in-base64-out \
  --payload '{"step":"grant"}' /dev/stdout          # {"status": "granted"}
```

## 5. Switch it off

Set `control_tower_enabled = false` (on prod: unset `PROD_CONTROL_TOWER`). The plan then wants to delete the resources, and the plan guard refuses
deletes in a deploy. So go in two steps:

1. **At once, no deletes:** `aws events disable-rule --name aref-<env>-tower-new-sales` stops the live looks.
   `aws lambda put-function-concurrency --function-name aref-<env>-tower --reserved-concurrent-executions 0`
   stops every step. Open runs then fail and the alarm rings.
2. **For good:** the owner runs the plan and the apply for that environment by hand, and reads the list of
   deletes first. It holds only `tower` resources. The state table keeps the cases.

The chat, the reports and the investigations do not depend on any of this.

## 6. Cost

- **Idle: about $0.30 a month**, for the one alarm: it reads three metrics, $0.10 each.
- **One case:** the models cost about $0.0016 on dev (29 Dec 2026). Step Functions makes about 14 state changes for a first run, $0.0004
  at $0.000025 each.

## 7. Run it on your own computer

From the replay button to the ticket, with scripted models: no AWS, no paid model, no cost. It needs the Python packages
and the sample data ([how to get them](../../README.md#try-it)), and Node 22 or later for the page.

```bash
cd web && npm ci && npm run build && cd ..
python -m eval.tower_local          # another port: --port 8090
```

1. The start takes about 30 seconds: it makes a small forecast store first.
2. Open http://127.0.0.1:8080 and press **Test account**. No password is asked. You are the approver "local-approver".
3. Press the replay button, wait for a case, and approve its ticket. It goes to the built-in store, never to Jira.

- The service, its routes and the function behind each step are the real ones. The state machine is walked from the same file that AWS runs.
- Only the control tower is set up here. The chats and reports of a signed-in person are not.
- Everything is in memory. It is gone when you stop the program.
- The program also prints an approver's token, for `curl`. It holds for one hour.
