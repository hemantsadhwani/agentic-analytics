# Runbook: traces, metrics and alarms (ADR-0037)

How to read one trace, what the metrics and alarms are, and how to switch each part. Profile
`agentic`, ap-south-1. `<env>` is `dev` or `prod`; every name starts with `aref-<env>`.

```bash
export AWS_PROFILE=agentic AWS_REGION=ap-south-1 MSYS_NO_PATHCONV=1
```

## 1. What exists

| Part | Where it lives | What it costs when idle |
|---|---|---|
| Spans | One JSON line per span (`"event": "span"`) in the log group of the function that made it | nothing |
| Metrics | One line per answer (`"event": "answer_metrics"`), which CloudWatch turns into four metrics in the namespace `Aref` | nothing without traffic |
| Alarms | One for each part that can fail (section 6), all to the SNS topic `aref-<env>-alarms` | about $0.10 a month per metric an alarm reads |
| Table recovery | Point-in-time recovery on the four DynamoDB tables | billed by table size: cents |
| Dependency scan | `.github/workflows/scan.yml` | nothing |
| Trace under each answer | The answer's last block (`trace`), built from the request's own spans (`trace_view.py`) | nothing |
| Operations page | `/ops` on the site; `GET /api/ops` and `GET /api/ops/trace/{key}` read two small items per answer in `aref-<env>-state` (kinds `ops` and `ops_trace`, kept 7 days; `ops.py`) | DynamoDB writes: cents |
| Dashboard | `aref-<env>-overview` in CloudWatch (`infra/modules/app/dashboard.tf`): the operator's view next to the alarms, with one line for each agent (tasks, errors, seconds) | free for the first three in the account |

Nothing here is a server, a container or a database of ours. No function has a new permission:
spans and metrics are log lines, every function could already write its own log, and the
Operations page reads the state table the service already uses. The page shows numbers and step
names only: never a question, an answer, a user id or an error's message.

The functions that make spans and metrics: `aref-<env>-service`, `-agui`, `-chat`, `-report`,
`-demand` and `-demand-worker`. The pipeline and MCP functions make none.

## 2. Is it on?

```bash
curl -s https://<site>/api/health
```

The field `observability` holds `traces` (`log`, `otlp`, or `null` for off) and `metrics` (the
namespace, or `null`).

## 3. Read one trace

```bash
python infra/trace_show.py aref-<env> last              # the newest answer
python infra/trace_show.py aref-<env> <trace id>        # one trace, by its 32-character id
python infra/trace_show.py aref-<env> <trace id> --hours 48
```

It asks CloudWatch Logs Insights for the span lines of one trace id across the six functions'
log groups, and prints one tree: each step, its time, and for a model call the tokens and the
cost. It reads logs and changes nothing.

Where a trace id comes from:

- the metrics line of every answer (`answer_metrics`) has `trace_id`;
- the first log line of an investigation (`investigate_started`) has `trace_id` beside the
  investigation id (`trace`);
- a forecast review shows its `trace_id` in `GET /api/reviews/<id>`, and both agents log it.

What the names mean:

| Span | Meaning |
|---|---|
| `invoke_agent <agent>` | One agent's work: `sales-assistant` (the root), `planner`, `sales`, `forecast`, `documents`, `relationships`, `writer`, `demand-planner` |
| `execute_tool <tool>` | A tool ran: `governed_sql`, `document_search`, `graph_query`, a forecast tool by its own name, `backtest` |
| `chat <model>` | One model call, with `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens` and `aref.cost_usd` |
| a plain name with `aref.kind` = `guardrail` | A check by code: `check`, `data_hash`, `reproduce_forecast` |
| any other plain name | A step of the flow: `understand`, `plan`, `write_sql`, `write_answer`, `verdict`, `note` |

A span in error ends with `ERROR:` and the fault's type. A failed agent is an error span; the
question's root span is not, when the answer still went out.

A forecast review is one trace across three functions. The tree marks each crossing with the
function's name in square brackets: the sales assistant's call (`client`), the demand agent's
door (`server`), then its worker (`consumer`). A planner's signature is a later request and its
own trace; that trace's root holds `review_trace_id`.

By hand, the same query:

```bash
aws logs start-query --start-time $(($(date +%s) - 21600)) --end-time $(date +%s) \
  --log-group-names /aws/lambda/aref-<env>-service /aws/lambda/aref-<env>-agui \
      /aws/lambda/aref-<env>-demand /aws/lambda/aref-<env>-demand-worker \
  --query-string 'fields @timestamp, service, name, ms, status | filter event = "span" and trace_id = "<trace id>" | sort start_ns asc'
aws logs get-query-results --query-id <id from the answer>
```

Drop `event = "span"` from the filter and the same trace id also returns both agents' own log
lines of a review (`demand_review_*`, `demand_*`).

## 4. What is never in a span

No question, prompt, answer, SQL text or user id, unless `AR_TRACE_CONTENT=1` is set on a
function (it is not set by Terraform). Names, times, tokens, cost, check results, task ids and
the investigation id are always there. The trace is not the audit: the run record
(`docs/runbooks/investigations.md`, section 7) and the task table hold what was answered.

## 5. The metrics

Namespace `Aref`, one dimension: `Environment` = `aref-<env>`.

| Metric | Meaning |
|---|---|
| `Answers` | 1 per question that reached the chat core (after the daily cap admitted it) |
| `AnswerErrors` | 1 when the core raised. "Refused", "not understood" and "ask again" are answers, not errors |
| `AnswerSeconds` | The time the core took |
| `AnswerCostUsd` | The model cost the answer carries (list-price estimate) |

The same line holds `route`, `status` and `trace_id` as plain fields. To count by route:

```bash
aws logs start-query --start-time $(($(date +%s) - 86400)) --end-time $(date +%s) \
  --log-group-names /aws/lambda/aref-<env>-service /aws/lambda/aref-<env>-agui \
  --query-string 'filter event = "answer_metrics" | stats count(*) as answers, sum(AnswerErrors) as errors, avg(AnswerSeconds) as avg_s, pct(AnswerSeconds, 95) as p95_s, sum(AnswerCostUsd) as usd by route'
```

## 6. The alarms

All fire on one bad five-minute period and send to `aref-<env>-alarms`. Dev has no e-mail on
that topic; prod mails the address in the repository variable `PROD_ALARM_EMAIL`.

| Alarm | Fires when |
|---|---|
| `aref-<env>-chat-errors` | The service function failed, or the HTTP API answered 5xx |
| `aref-<env>-stream-errors` | The stream function failed, or its function URL answered 5xx |
| `aref-<env>-demand-errors` | The demand agent's front door failed, or its URL answered 5xx |
| `aref-<env>-demand-worker-errors` | The demand worker failed (an exception or its time limit) |
| `aref-<env>-report-failures` | A report run ended as failed, or the report function hit its time limit. The row on the Reports page says why |
| `aref-<env>-pipeline-errors` | The forecast pipeline function failed |
| `aref-<env>-budget-near-cap` | Answers in the last 24 hours reached 80% of the daily question cap |
| `aref-<env>-model-backups` | The chat model could not answer and the backup model did. Look for `model_backup` lines: `error` says why |
| `aref-<env>-ingest-failed` | A run of the document pipeline failed ([runbook](ingestion.md)) |
| `aref-<env>-sales-failed`, `aref-<env>-sales-timed-out` | A run of the sales pipeline needs a person ([runbook](sales_pipeline.md)) |
| `aref-<env>-long-failed` | A long investigation failed ([runbook](long_investigations.md)) |
| `aref-<env>-tower-failed` | A run of the control tower failed after its retries ([runbook](control_tower.md)); on dev since 29 Dec 2026, not on prod |
| `aref-<env>-improve-failed`, `aref-<env>-improve-timed-out` | A run of the improvement team did not end ([runbook](improvement_team.md)); on dev since 29 Dec 2026, not on prod |
| `aref-<env>-guardrail-skipped` | A Bedrock guardrail check failed and the answer went on without it. Look for `guardrail_skipped` lines |

An alarm exists only where its part is switched on.

```bash
aws cloudwatch describe-alarms --alarm-name-prefix aref-<env>- \
  --query "MetricAlarms[].[AlarmName,StateValue]" --output table
```

When one fires: read the function's log for the last ten minutes, then the trace of a failed
answer (section 3). The budget alarm is an early warning: the cap itself is enforced by code and
resets at 00:00 UTC.

## 7. Switches

| To do this | Change |
|---|---|
| Stop making spans | Terraform variable `trace_export = "off"` (default `"log"`); `AR_TRACE_EXPORT` leaves the functions |
| Stop the metrics lines and the budget alarm | `metrics_namespace = ""` (default `"Aref"`) |
| Put prompt and answer text into spans, for one debugging session | Set `AR_TRACE_CONTENT=1` on one function by hand, and remove it again. The next deploy removes it too |

Both variables live in `infra/modules/app/variables_observability.tf`; the environments use the
defaults. A change is a commit and a deploy, like any other.

`trace_export = "otlp"` sends the spans to CloudWatch's trace address instead of the log. It is
built and tested, and not used: the functions' roles may not call that address. Granting it is a
change to the deploy role's policy (`infra/bootstrap/`), which only the owner makes.

## 8. Restore a table

Point-in-time recovery keeps 35 days. A restore makes a NEW table; it never overwrites.

```bash
aws dynamodb describe-continuous-backups --table-name aref-<env>-state \
  --query "ContinuousBackupsDescription.PointInTimeRecoveryDescription"
aws dynamodb restore-table-to-point-in-time --source-table-name aref-<env>-state \
  --target-table-name aref-<env>-state-restored --restore-date-time 2026-12-16T10:00:00Z
```

Read what you need from the restored table, then delete it by hand: it is billed like any
table, and Terraform does not know it exists.

## 9. The dependency scan

The workflow `scan` runs on every pull request, on every push to `main`, weekly, and by hand.
It checks the two pinned package lists the images are built from with `pip-audit`, and the web
console's packages with `npm audit`. It is not part of the deploy: a red scan means "read the
advisory and bump the pin", never "the site is down".

**What it does not cover.** The zip function `aref-<env>-chat` has no pinned list: its packages
are resolved when it is built. It serves no traffic since the agent service took over `/api`.

**Open finding, 16 Dec 2026 (the scan's first run).** `orjson` 3.13.0 in the service image has
four advisories, published 8 to 10 Dec 2026: PYSEC-2026-4403 (a key mix-up in `loads`), 4405
(use-after-free in `loads`), 4404 and 4406 (heap overflows in `dumps`). 3.13.0 was the newest
release on PyPI that day, and the first of the four reaches back to 2.0.10, so no pin escapes
them. The scan for that list stays red until a fixed release is pinned. That is the scan working.

What we know about our exposure:

- The library is there only because `langgraph-sdk` and `langsmith` require it.
- Our own code never imports it (`tests/infra/test_orjson_guard.py`).
- Each flaw needs data to reach `orjson.loads` or `orjson.dumps`. The whole offline suite ran
  with every call counted: 2,530 tests, 0 calls. The callers inside LangGraph are its remote
  client and its Valkey and SQLite stores, which this product does not use.
- `tests/orjson_guard.py` keeps counting on every test run. A change that starts calling the
  library fails the run and names the caller.

This is a statement about the paths the tests cover, with fake models. It is not a proof about
every input on the deployed service.

When a fixed release appears: run `python infra/linux_deps.py service --write`, check the new
pin, and remove the guard (the file says how).

## 10. One small load test

```bash
python infra/load_test.py https://<site> --path /api/health --requests 40 --concurrency 8
python infra/load_test.py https://<site> --ask "Sales by month, 2013" --requests 12 --concurrency 6
```

It prints the counts by HTTP status and the p50, p95 and slowest time. `--ask` costs model
calls and counts against the daily cap, so keep it small. A 429 is the limiter working: the
gateway admits a burst of 5 and then 2 a second.
