# Runbook: the Sales Control Tower (ADR-0053)

How to switch the tower on, prepare a demo, look at a case that failed, and switch it off. Profile `agentic`,
ap-south-1. `<env>` is `dev` or `prod`; every name starts with `aref-<env>`.

**State today (29 Dec 2026):** the switch is on for dev and off for prod. It is not deployed yet, so no command on this
page has been run. The owner's steps for the first deploy: [first_deploy_of_the_tower.md](first_deploy_of_the_tower.md).
How a case moves through the code: [start here](../guide/start_here.md).

```bash
export AWS_PROFILE=agentic AWS_REGION=ap-south-1 MSYS_NO_PATHCONV=1
TF=terraform          # 1.11+
```

## 1. Switch it on

`control_tower_enabled` in `infra/envs/<env>/variables.tf`. Sign-in and the service image must be on: without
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
2. Wait until a case says "Wait for a person". How long that takes is not measured yet.
3. Press the replay button when you show it. Your prepared case stays usable until a case of the new run waits.

Each press takes the next month in turn: June, July, September 2013. June opens five cases.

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
| Closed as `failed`, first row "used up" | The day's cap was reached before the case began. | Wait until 00:00 UTC. The alarm does not ring. |
| Closed as `failed`, a later row failed | A step failed three times. The alarm rings. | Read the log line. Press replay for a new case. |
| "The demand agent did not answer" | The review took over three minutes, or that agent is down. The case went on without it. | [Its runbook](demand_agent.md). |
| "The ticket could not be opened yet" | The yes is kept. | Send the yes again after two minutes. |
| No live case after a sales run | The newest month had nothing new to say, or its case is open already. | Nothing. One series and month gives one live case. |

## 5. Switch it off

Set `control_tower_enabled = false`. The plan then wants to delete the resources, and the plan guard refuses
deletes in a deploy. So go in two steps:

1. **At once, no deletes:** `aws events disable-rule --name aref-<env>-tower-new-sales` stops the live looks.
   `aws lambda put-function-concurrency --function-name aref-<env>-tower --reserved-concurrent-executions 0`
   stops every step. Open runs then fail and the alarm rings.
2. **For good:** the owner runs the plan and the apply for that environment by hand, and reads the list of
   deletes first. It holds only `tower` resources. The state table keeps the cases.

The chat, the reports and the investigations do not depend on any of this.

## 6. Cost

- **Idle: about $0.30 a month**, for the one alarm: it reads three metrics, $0.10 each.
- **One case:** not measured on real models. Step Functions makes about 14 state changes for a first run, $0.0004
  at $0.000025 each.
