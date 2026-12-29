# Runbook: "why did it change?" investigations (ADR-0035)

How to switch investigations off and on, change the planner model and the caps, and read what one
run did. Profile `agentic`, ap-south-1. `<env>` is `dev` or `prod`; every name starts with
`aref-<env>`.

```bash
export AWS_PROFILE=agentic AWS_REGION=ap-south-1 MSYS_NO_PATHCONV=1
TF=terraform          # 1.11+
```

An investigation runs inside the chat core. It needs no resource of its own: only two environment
values on the functions that run the core, and the right to call the planner's model
(`infra/modules/app/investigate.tf`). It starts only when both of these hold:

- `INVESTIGATE_ENABLED=1` on the function, and
- the request came through one of the two AG-UI routes, `POST /api/agui` (the public page) or
  `POST /api/me/agui` (signed in). Only those routes set the internal flag (`api/routes/chat.py`); the
  buffered routes and the raw Lambda handlers drop it.

So in the cloud, investigations run on `aref-<env>-agui`, the function behind those two routes
(`infra/modules/app/agui.tf`).

## 1. Is it on, and with which model and caps?

```bash
curl -s https://<site>/api/health
```

The field `investigate` holds `enabled` (the switch), `planner_model` (the model the investigator
really uses) and `caps` (`tasks_per_round`, `rounds`, `model_calls`, `usd`, `hard_stop_seconds`, as
a run reads them, with environment overrides applied). `caps` is `null` when the playbook cannot be
read.

## 2. Switch investigations off or on

The switch is the Terraform variable `investigate_enabled` (default `true`) in
`infra/envs/dev/variables.tf` and `infra/envs/prod/variables.tf`. Terraform turns it into
`INVESTIGATE_ENABLED` = `"1"` or `"0"` on the chat, service and AG-UI functions (they share one
environment, `local.chat_env` in `api.tf`). Off means a "why" question gets the answer it got
before the feature: "not understood", with ways to ask instead.

The deploy and promote workflows do not pass this variable, so each run applies the file's default.

- **To keep it off:** set `default = false` in `infra/envs/<env>/variables.tf`, commit, and deploy
  as usual (a push to `main` for dev; "Promote to prod" for prod,
  [prod_and_deploys.md](prod_and_deploys.md)). The plan changes function settings in place;
  nothing is created or destroyed. It may also remove the policy statement for the planner's
  model, if no other route uses that model.
- **To switch it off at once,** without waiting for a deploy: a by-hand apply, as for the
  product's kill switch ([dev_deploy.md](dev_deploy.md), the end of step 10, for dev;
  [prod_and_deploys.md](prod_and_deploys.md) step 30 for prod), with
  `-var investigate_enabled=false` instead of `-var api_enabled=false`. The next deploy or
  promotion sets it back to the file's default.
- **Check:** `/api/health` says `"enabled": false`. The smoke test then reports the investigation
  check as `off`, which is not a failure.

`api_enabled=false` (the product's own kill switch) stops investigations too: the chat core then
refuses every question with no model call.

## 2a. Put the planner back on every question

The Terraform variable `planner_mode` in `infra/envs/<env>/variables.tf` says when an
investigation asks the planner model. It becomes `INVESTIGATE_PLANNER` on the functions.

| Value | What happens |
|---|---|
| `when_needed` (default) | Code measures every split first. The planner plans round 2 only when no part stands out |
| `always` | The planner plans both rounds, as before 27 Dec 2026. **This is the rollback** |
| `never` | Code only |

Set the default, commit and deploy as usual. Only a function setting changes. To see what a run
did, read the line on the run board ("Planner not needed: ...", "Planner called: ...") or
`plan_note` in the answer. An unknown value stops every investigation with an error, so the
Terraform variable refuses it.

## 3. Change the planner model

`PLANNER_MODEL` (default `deepseek.v3.2`) is used for the planner, the analyst's cut and drill
picks, the second round and the summary. The documents agent uses the chat model (`LLM_MODEL`),
and the relationships agent uses the graph route's models. `PLANNER_MODEL` applies only when the
product runs on Bedrock Converse; offline, the product's own provider (the fake) is used
(`investigator.planner_provider`).

In Terraform it is the module variable `planner_model` (`investigate.tf`). The environments do not
set it today, so both use the default. To change it in one environment:

1. Add `planner_model = "<model id>"` to the `module "app"` block in `infra/envs/<env>/main.tf`.
   Use a model that Bedrock serves on demand in ap-south-1.
2. Commit and deploy as usual. The plan changes `PLANNER_MODEL` on the functions, and adds an
   `InvestigationPlannerModel` statement to the chat role when that role may not yet call the model.
3. Check `/api/health`: `investigate.planner_model` names the new model. Run the smoke test
   (section 8).

Locally, `PLANNER_MODEL=<id>` in the shell does the same for
`python -m agentic_reporting.agents.investigation ... --provider bedrock-converse`.

## 4. The caps

The caps live in the playbook, `skills/investigate-a-change/rules.yaml` (`caps:`).
`agentic_reporting/agents/investigation/limits.py` reads them and lets an environment variable override each
one:

| Cap | What it bounds | Environment override | Default |
|---|---|---|---|
| `tasks_per_round` | tasks in one round (1 to 6) | `INVESTIGATE_MAX_TASKS` | 6 |
| `rounds` | rounds (1 or 2; 1 = no second round) | `INVESTIGATE_MAX_ROUNDS` | 2 |
| `model_calls` | model calls in one run, from every thread | `INVESTIGATE_MAX_CALLS` | 16 |
| `usd` | dollars in one run | `INVESTIGATE_MAX_USD` | 0.02 |
| `task_seconds` | seconds for one task | `INVESTIGATE_TASK_SECONDS` | 15 |
| `writer_start_seconds` | tasks, retries and the second round stop by this time; then the writer starts | `INVESTIGATE_WRITER_START_SECONDS` | 60 |
| `hard_stop_seconds` | the whole run; no model call after it | `INVESTIGATE_HARD_STOP_SECONDS` | 75 |
| `daily_investigations` | investigations a day (section 6) | `INVESTIGATE_DAILY_MAX` | 60 |

`rules.yaml` also holds caps with no environment override: `follow_up_tasks` (4),
`cuts_per_task` (3), `drills_per_task` (2) and `summary_sentences` (3).

Every value is validated again after the overrides (`playbook.Caps`): for example
`task_seconds <= writer_start_seconds < hard_stop_seconds` must hold.

Terraform sets none of the `INVESTIGATE_MAX_*` overrides today. To change a cap in the cloud,
either change `rules.yaml` and add a line to `skills/investigate-a-change/CHANGELOG.md` (every
environment gets it with the next deploy), or add the variable to `local.chat_investigate_env` in
`infra/modules/app/investigate.tf`. Both are reviewed commits. Check `/api/health` afterwards.

The dollar cap is checked before each call, so a run can pass it by at most the calls already in
flight (`limits.py`).

## 5. What a "partial" answer means

A run's status is `done` or `partial` (`agents/investigation/graph.py`, `record_node`). It is `partial`
when something did not finish:

- a task ran past its time (`task_seconds`, or the time left before `writer_start_seconds`);
- a model call was refused because the run's calls, dollars or time were used up;
- the second round was skipped because the writer's start time had come;
- the summary was not written in time.

The answer still shows everything that was checked, and adds one line, "Did not finish: ...",
naming each part. If there is no model summary, the answer is the code-written lines alone
(`answer_mode` `code`). A task that fails with an error, rather than a cap, is marked `failed` on
the board; it does not make the run `partial`.

What to do: read the run record (section 7). If runs are often partial for the same reason, look at
that cap. Raise it only by a reviewed change (section 4).

## 6. The daily investigation counter

Each admitted investigation counts once. The cap is `daily_investigations` (60). Days are UTC, so
the count starts again at 00:00 UTC.

- **Public page** (`demo_api.investigation_counter`): one counter for everyone, in the budget table
  `aref-<env>-budget`, item `day = "investigate#<YYYY-MM-DD>"`, attribute `calls`. A new day is a
  new item; old items expire after 30 days (TTL). Each investigation's model calls after the first
  are also added to the page's own daily call counter (item `day = "<YYYY-MM-DD>"`), and its cost to
  that day's spend, so investigations use the page's daily budget too.
- **Signed in** (`web_api.investigator`): one counter per person, in the state table
  `aref-<env>-state`, item `pk = "u:<id>"`, `sk = "budget#<YYYY-MM-DD>"`, attribute
  `c_investigations`. The model calls after the first go on the same item (`c_calls`), the person's
  daily budget. The item expires three days after its day starts.

When the counter is full the answer says so (status `limited`), names the cap, and says when it
resets. No model is called.

```bash
aws dynamodb get-item --table-name aref-<env>-budget \
  --key '{"day":{"S":"investigate#2026-12-15"}}'
```

To give the public page its day back (for example after a test), delete that one item: the next
investigation starts the count again.

## 7. Read one run record

Each run writes one item to the state table, `aref-<env>-state` (`agents/investigation/record.py`):

- `pk` = the owner: `org` on the public page, `u:<id>` when signed in;
- `sk` = `investigation#<id>`; the id is `inv-<UTC time>-<8 hex>`, so the newest sorts last;
- `body` = the record as one JSON string; kept 90 days.

```bash
aws dynamodb query --table-name aref-<env>-state \
  --key-condition-expression "pk = :o AND begins_with(sk, :p)" \
  --expression-attribute-values '{":o":{"S":"org"},":p":{"S":"investigation#"}}' \
  --no-scan-index-forward --max-items 1 --query 'Items[0].body.S' --output text
```

The body holds:

| Field | What it is |
|---|---|
| `id`, `question`, `status`, `at` | the run, the question, `done` or `partial`, when it was written |
| `scope`, `periods`, `understood`, `data_notes` | the metric and filters, the two periods, how the question was read, the data-gap lines |
| `plan_source`, `planner`, `follow_up`, `notes` | where the plan came from (the model, or the standard plan), the planner's attempts and problems, the second round, code's notes |
| `tasks` | each task: agent, ask, round, status, ms, steps, note, the mover it drilled into, and what it used (tools, SQL, row counts) |
| `findings` | each finding: its task, agent, title, status, the checker's verdict (`checked`), note, source ids |
| `unfinished` | what did not finish (section 5) |
| `answer_mode`, `text`, `summary_check`, `writer` | how the answer was written, its text, the summary's check, the writer's attempts |
| `model_calls`, `input_tokens`, `output_tokens`, `cost_usd`, `ms`, `calls` | the meter: totals, and one entry per model call (who, model, tokens, cost, ms) |
| `truncated` | present when the record was trimmed to fit DynamoDB's item size |

If the write fails, the answer still goes out, and the log says `investigate_record_failed`. With no
state store, the log says `investigate_record_skipped`.

## 8. Logs

Each event is one JSON line on stdout, in `/aws/lambda/aref-<env>-agui`. Field `event` names it and
field `trace` holds the investigation id (`record.log`).

| Event | When |
|---|---|
| `investigate_gate` | the gate asked back or refused (`kind` `ask`), or the daily cap was full (`kind` `limited`); `trace` is `-` |
| `investigate_started` | a run began: question, metric, periods, owner |
| `investigate_plan` | the plan: its source, the tasks, notes |
| `investigate_task_started`, `investigate_task_finished` | each task, with status, ms, note and findings |
| `investigate_retry` | a failed pick got its one retry |
| `investigate_follow_up` | the second round's tasks |
| `investigate_written` | the answer was written: `answer_mode`, whether the check passed |
| `investigate_recorded`, `investigate_record_skipped`, `investigate_record_failed` | the run record |
| `investigate_charge_failed` | the extra model calls could not be added to the daily counter |
| `investigate_finished` | status, `answer_mode`, model calls, cost, ms |
| `investigate_failed` | the run raised; the person was told to ask for the two periods' numbers instead |

```bash
aws logs filter-log-events --log-group-name /aws/lambda/aref-<env>-agui \
  --filter-pattern '{ $.event = "investigate_finished" }' --start-time $(( ($(date +%s) - 3600) * 1000 ))
aws logs filter-log-events --log-group-name /aws/lambda/aref-<env>-agui \
  --filter-pattern '{ $.trace = "inv-20261215T101500Z-1a2b3c4d" }'
```

## 9. The smoke test

The deploy and promote workflows run `python infra/smoke.py <site> --site ...`. Its investigation
check (`investigation_main`) sends the first example question, "Why did total sales fall in
December 2013?", to `POST /api/agui` with `forwardedProps.progress = "1"`, and checks:

- the events start with `RUN_STARTED` and end with `RUN_FINISHED`, with no `RUN_ERROR`;
- at least one `SUBAGENT_STARTED`, and every sub-agent that started finished or failed;
- a `working` snapshot whose first block is the plan;
- the last snapshot has status `answered`, a plan block and at least two findings.

When `/api/health` says investigations are off, the check is reported as `off`, not as a failure.
When health says on and the answer came by any other route, it fails. With `--no-stream` there is
no AG-UI check at all. The page check also asserts that `/investigate` serves the page.
The check costs one investigation.
