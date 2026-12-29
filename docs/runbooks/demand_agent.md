# Runbook: the demand-planning agent (ADR-0036)

How the demand-planning agent is deployed, how to switch it off and on, how to make a person a
demand planner, where its logs are, and what it costs when nobody uses it. Profile `agentic`,
ap-south-1. `<env>` is `dev` or `prod`; every name starts with `aref-<env>`.

```bash
export AWS_PROFILE=agentic AWS_REGION=ap-south-1 MSYS_NO_PATHCONV=1
TF=terraform          # 1.11+ for the environment roots (S3 lock file)
```

The sales assistant reaches the agent over the A2A protocol. It gets a token from Cognito with its
own machine client, then calls the agent's public URL with that token. The agent opens a forecast
review; a demand planner (a person) signs it off; the sales assistant reads the result. The
Terraform is `infra/modules/app/demand.tf`.

## 1. What exists

Everything below exists only when the pipeline image exists and sign-in is on. Without either,
none of it is created, and the sales assistant gets `DEMAND_ENABLED=0` only.

| Resource | Name | What it is for |
|---|---|---|
| Lambda (image) | `aref-<env>-demand` | The front door. A function URL with auth `NONE`: the agent card at `/.well-known/agent-card.json` is public; every task call must carry a bearer token, which the code checks. 1024 MB, 30 s. |
| Lambda (image) | `aref-<env>-demand-worker` | Does one review: reads the warehouse and the forecast store from S3, calls one model, writes the result. 3,008 MB (two CPUs; Terraform var `demand_worker_memory_mb`), 600 s, 1 GB of `/tmp`. AWS retries it 0 times; the code retries once itself. |
| DynamoDB table | `aref-<env>-demand-tasks` | The agent's tasks and its daily counter. `pk`/`sk`, items expire by the `ttl` attribute. On demand. |
| Cognito resource server | `aref-<env>-demand` | Four scopes: `review.request`, `review.request.tower` (the control tower asks, with no person), `review.read`, `review.sign`. |
| Cognito app client | `aref-<env>-sales-assistant` | The sales assistant's own identity. `client_credentials` only, with a secret; no person signs in through it. Access tokens last 60 minutes. |
| Cognito group | `demand-planner` | Members may sign off a review, never one they asked for themselves. |
| IAM roles | `aref-<env>-demand`, `aref-<env>-demand-worker` | Both wear the workload boundary. Front door: items on the task table, invoke the worker, its logs. Worker: read the warehouse and the forecast store, items on the task table, one Bedrock model, its logs. In prod both may also pull dev's pipeline image. |
| API routes | `GET /api/reviews`, `GET /api/reviews/{id}` (public); `POST /api/me/reviews`, `GET /api/me/reviews`, `GET /api/me/reviews/{id}`, `POST /api/me/reviews/{id}/decision` (JWT authorizer) | The sales assistant's own review routes, on the same API Gateway integration as every other `/api` route. CloudFront needs no change: `/api/*` already goes to API Gateway. |

Both functions run the pipeline image (`forecasting/Dockerfile.lambda`, which now also copies
`demand_agent/`); each overrides the image command with its own handler
(`demand_agent.lambda_front.handler`, `demand_agent.worker.handler`). Dev builds the image once;
prod runs it by digest, as the pipeline does.

The front door's URL also needs the second Lambda permission (only the URL may invoke it). The
deploy adds it after each apply with `infra/function_url_access.py ensure`, as for the AG-UI
function, and the smoke step checks it.

The outputs: `demand_agent_url`, `demand_agent_card_url`, `demand_function`,
`demand_worker_function`, `demand_table`, `demand_planner_group`, `demand_enabled`.

```bash
$TF -chdir=infra/envs/<env> output demand_agent_card_url
curl -s "$($TF -chdir=infra/envs/<env> output -raw demand_agent_card_url)"
```

## 2. Switch the agent off or on

The switch is the Terraform variable `demand_enabled` (default `true`) in
`infra/envs/dev/variables.tf` and `infra/envs/prod/variables.tf`. Terraform turns it into
`DEMAND_ENABLED` = `"1"` or `"0"` on the service, AG-UI and zip chat functions (they share
`local.chat_env`, `api.tf`). Off means the sales assistant hides reviews and calls nothing.

It is an environment change only: the functions update in place, and no resource is created or
destroyed (the plan guard refuses deletes anyway). The agent itself stays deployed; its card stays
readable, and its task calls still need a token.

- **To keep it off:** set `default = false` in `infra/envs/<env>/variables.tf`, commit, deploy as
  usual (a push to `main` for dev; "Promote to prod" for prod).
- **To switch it off at once:** a by-hand apply, as for the product's kill switch
  ([dev_deploy.md](dev_deploy.md), the end of step 10, for dev;
  [prod_and_deploys.md](prod_and_deploys.md) step 30 for prod), with
  `-var demand_enabled=false`. The next deploy or promotion sets it back to the file's default.
- **Check:** the output `demand_enabled` is `false`. The deploy then skips the smoke test's
  `--demand` check (it runs only while the switch is on).

`api_enabled=false` (the product's own kill switch) does not stop the agent's front door: it stops
the sales assistant, which is the agent's only machine client.

## 3. Make a person a demand planner

The same pattern as the `approver` group ([dev_deploy.md](dev_deploy.md), step 36):

```bash
POOL=$($TF -chdir=infra/envs/<env> output -raw user_pool_id)
aws cognito-idp admin-add-user-to-group --user-pool-id "$POOL" --username asha --group-name demand-planner
aws cognito-idp admin-list-groups-for-user --user-pool-id "$POOL" --username asha --query 'Groups[].GroupName' --output text
```

A Google user's name is `google_<Google's id>`. Find it by e-mail first:

```bash
aws cognito-idp list-users --user-pool-id "$POOL" --filter 'email = "asha@example.com"' \
  --query 'Users[].Username' --output text
```

The group reaches the token at the person's **next sign-in**: a token already issued keeps the
groups it had. To take the role away, `admin-remove-user-from-group` with the same arguments; it
also takes effect at the next sign-in (or when the current token expires, at most 60 minutes).

The person who asked for a review can never sign it off, even with this group. That rule is in the
agent's code, not in Cognito.

Only a review whose verdict is "raise at the next model review" waits for a planner. The agent
completes a "keep" or "watch" review itself (since 17 Dec 2026), and nobody signs it.

An environment with one planner still has one limit: if that planner asks for a review that then
waits, nobody can sign it. It happened on dev on 16 Dec 2026. It blocks nothing now: the verdict is
on the page, and "Run again" replaces the waiting review with a new one (the old one becomes
`canceled`, "Replaced by a newer review of the same series and month."). To get a signature, let a
person outside the group ask, or add a second person to the group (they sign in again, then
sign), and remove them afterwards if the role was only for that.

## 4. Logs

Each function writes to its own log group (kept `log_retention_days`: 14 days in dev, 30 in prod):

| Log group | Function |
|---|---|
| `/aws/lambda/aref-<env>-service` | the sales assistant's buffered `/api` routes, including `/api/reviews` and `/api/me/reviews` |
| `/aws/lambda/aref-<env>-agui` | the sales assistant's AG-UI stream |
| `/aws/lambda/aref-<env>-demand` | the agent's front door |
| `/aws/lambda/aref-<env>-demand-worker` | the agent's worker |

Every A2A request carries the caller's `trace_id` (`demand_agent/contracts.py`), logged on both
sides. This CloudWatch Logs Insights query finds one trace across all four groups, oldest first:

```bash
NOW=$(date +%s)
QID=$(aws logs start-query \
  --log-group-names /aws/lambda/aref-<env>-service /aws/lambda/aref-<env>-agui \
                    /aws/lambda/aref-<env>-demand /aws/lambda/aref-<env>-demand-worker \
  --start-time $((NOW - 86400)) --end-time "$NOW" \
  --query-string 'fields @timestamp, @log, event, trace_id, @message
| filter trace_id = "<trace id>"
| sort @timestamp asc
| limit 200' --query queryId --output text)
sleep 5; aws logs get-query-results --query-id "$QID"
```

Logs Insights finds `trace_id` on its own when a log line is one JSON object. Both sides name the
field `trace_id` and the review `task_id` in every line about a review: the sales assistant's
events start with `demand_review_`, the agent's with `demand_` (the worker's with
`demand_worker_`). `tests/demand_agent/test_demand_interop.py` proves one trace id joins both sides' lines,
and that no token is in any of them. The investigation's own lines use `trace`
([investigations.md](investigations.md) section 8); they are a different id.
Logs Insights bills per GB of log data scanned; a one-day window over these four groups is small.

## 5. The daily cap

The front door accepts at most `DEMAND_DAILY_CAP` reviews per UTC day, from every caller together
(Terraform variable `demand_daily_cap`, default 40). It counts them in its own task table. Over the
cap it refuses the new review; it calls no model and starts no worker. The cap and the count's
item layout belong to the agent's code (`demand_agent/`).

A review that is refused (a duplicate, a malformed request) takes no place under the cap. A
review whose hand-off to the worker failed keeps its place. A review that is run again takes a
new place: the cap is what bounds "Run again".

### A review that stops moving

The worker function lives at most 600 seconds. If AWS stops it, or never starts it, no code runs
to mark the review. So the agent checks on every read: a review still `submitted` or `working`
with no write for 15 minutes is set `failed` there and then ("The review stopped before it
finished"), and its series and month can be asked again. Nothing is scheduled for this. To see
why a worker stopped, read its log group for the review's `task_id`; a timeout shows as
`Task timed out after 600.00 seconds`, with no `demand_worker_ready` line after it.

To change the cap in one environment, add `demand_daily_cap = <n>` to the `module "app"` block in
`infra/envs/<env>/main.tf`, commit, deploy. `0` accepts no review at all (the switch in section 2
is the clearer way to stop the feature).

## 6. What it costs when idle

Nothing runs while nobody asks. Per resource:

| Resource | When idle |
|---|---|
| Both Lambda functions | $0: billed per request and per GB-second of run time. No provisioned concurrency. |
| The function URL | $0: no charge of its own beyond the function's requests. |
| The task table (on demand) | $0 for requests. Its stored items are billed per GB-month; they are small and expire by TTL. Point-in-time recovery is on, as for the app's other tables. |
| The resource server, the group | $0. |
| The machine client | $0 a month: Cognito bills machine-to-machine use per successful token request, not per app client ("There is no additional charge for the number of app clients", Cognito pricing page, read 16 Dec 2026). There is no free tier for these token requests. The sales assistant caches a token for up to its 60-minute life, so it asks for a new one at most about once an hour per running copy, and only while it calls the agent. |
| Log groups | $0 with no traffic; log data is billed when written and stored. |
| The worker's model | per call only; one review is the only time it is called. |

There is no alarm, schedule or always-on part in `demand.tf`.

## 7. The client secret and its limits

The sales assistant's client secret is made by Cognito (`generate_secret = true`). It lives in two
places, both encrypted at rest:

- the Terraform state (S3, encrypted; only the deploy role and an admin read it);
- the environment of the service, AG-UI and zip chat functions (`DEMAND_CLIENT_SECRET`), marked
  `sensitive` in Terraform so no plan or output prints it.

With `secrets_manager_enabled = true` the second place changes: the functions carry only the ARN of a
secret in AWS Secrets Manager (`DEMAND_CLIENT_SECRET_ID`) and read it when they first need it
(`agentic_reporting/core/secret_store.py`, `infra/modules/app/secrets.tf`). CloudTrail then logs each read,
and it costs $0.40 a month. It is off by default, because the deploy role and the workload boundary
need new rights first. To switch it on:

1. An admin applies `infra/bootstrap` once. Expect two things to add (the policy
   `aref-deploy-secrets` and its attachment) and one to change (the boundary: read one secret).
   The same plan may also show the sales pipeline's two, the virus scan's two, and the boundary lines of the
   long investigations and the virus scan: at most 6 to add, 1 to change, 0 to destroy.
2. Set `secrets_manager_enabled` to `true` in `infra/envs/<env>/variables.tf` and deploy.
3. Open a forecast review on the site. If the secret cannot be read, reviews show as not available
   and the log has a `secret_unreadable` line; nothing else stops.

The limits that follow:

- While the switch is off, anyone who can read a function's configuration
  (`lambda:GetFunctionConfiguration`) can read the secret. Today that is the deploy role and an account admin.
- No rotation is automated. Changing `generate_secret` or replacing the client makes Terraform plan
  a replace, which the plan guard refuses in CI; a new secret is therefore a reviewed, by-hand step
  by an admin, followed by a normal deploy so the functions get it. Not verified here: whether
  Cognito's own secret-rotation API (a second secret on the same client) suits this, and whether
  the pinned provider (5.100.0) can manage it.
- The secret only gets tokens with the four review scopes for this one resource server. It cannot
  sign a person in, and it gives no AWS rights.

## 8. The smoke test

The deploy and promote workflows run `python infra/smoke.py <site> ... --demand <agent url>` while
the agent exists and its switch is on. With no credentials it checks:

- `GET <agent url>/.well-known/agent-card.json` answers 200 JSON whose skills include
  `review-forecast`;
- a task call with no token (JSON-RPC `GetTask` with `A2A-Version: 1.0`) answers 401;
- `GET <site>/api/reviews?series_id=total&period=2013-06` answers 200 JSON with
  `"available": true`.

No model is called. Before the smoke test, `infra/function_url_access.py check --function
aref-<env>-demand` checks the URL's two permissions.

## 9. What the first deploy proved, and what is still open

Proved on dev, 16 Dec 2026 (`release-d2aaa1c`; details in
[the evidence page](../evidence/a2a_demand_agent.md), section 8):

- The deploy role may create the API Gateway routes and the Cognito resource server, client and
  group. The apply made all of them with no refused call.
- A `client_credentials` client works on this pool's Lite tier: a token for each scope.
- The agent's own behaviour: the card, the 401, the scope rules, a review through the worker.

- A review asked by a signed-in person on the dev page: the door's role wrote it and started the
  worker, the verdict came in 81 seconds, a second person signed it, and one trace id selects its
  lines in three log groups (the evidence page has the table).

Proved on prod the same day, after the promote of `release-d2aaa1c`: the card, the 401s, and one
review asked by a test user and signed by the planner on the live page (the evidence page,
section 9).

## 10. Checks to run by hand

**The image loads.** Every deploy does this; by hand:

```bash
aws lambda invoke --function-name aref-dev-pipeline --cli-binary-format raw-in-base64-out \
  --payload '{"check":"imports"}' out.json && cat out.json      # {"ok": true, ...}; runs nothing
```

A 502 from the agent's address with `PermissionError` in `/aws/lambda/aref-<env>-demand` means
the image's files are not readable by the function's user. `infra/package_pipeline_source.py`
sets the mode (`READABLE`); `tests/demand_agent/test_demand_infra.py` checks it.

**One winner when many sign at once, on the real table.** With AWS credentials:

```bash
DEMAND_TEST_TABLE=aref-dev-demand-tasks pytest tests/demand_agent/test_demand_store.py -k eight_signers
```

It writes under random names, counts against its own "day", and deletes its rows.

## 11. How long a review takes

Measured on dev, 16 Dec 2026 (`release-873ad38`): about 25 seconds on a warm worker, about 45
from a cold start. Before that release: 60 and 137. Most of it is the re-test of `auto_arima`
on all 40 bottom series.

**How the re-test runs.** `auto_ets` and `auto_arima` are re-tested in one process per CPU
(`demand_agent/retest.py`); the other six models in the worker's own process. The numbers are
the same either way. The worker has two CPUs at 3,008 MB.

**Time it on the worker itself.** This reads the store and the warehouse, re-tests every model
and writes nothing. It opens no task and calls no model.

```bash
aws lambda invoke --function-name aref-dev-demand-worker \
  --payload '{"check":"retest","compare":true}' --cli-binary-format raw-in-base64-out \
  --cli-read-timeout 620 out.json && cat out.json
```

| Field | Meaning |
|---|---|
| `cpus`, `workers` | CPUs Lambda gave, and processes the re-test used |
| `seconds` | Seconds per model, as a review runs them |
| `one_process_seconds` | With `compare`: the two split families again, in one process |
| `equal` | With `compare`: the split frame equals the one-process frame. Must be `true` |
| `data_hash_matches` | The sales history is the one the forecast was made on |

Each review also logs its own split: `demand_worker_ready` carries `seconds` and `retest_seconds`.

**If a split fails.** The log line `demand_worker_retest_in_one_process` names the model and the
error. That review still finishes, in one process, and the worker does not split again until it
restarts. A child that runs past 60 seconds is killed.

**Switches.** `DEMAND_RETEST_WORKERS` (environment, a number from 1 to 6) overrides the count;
`1` turns the split off. Terraform does not set it today, so the worker uses its CPU count. `demand_worker_memory_mb`
(Terraform, 2,048 to 10,240) sets the worker's size. More than 3,008 MB gives more CPUs; whether
this account allows it was not tried.

A cold start can run past Lambda's 10-second limit for loading code, so Lambda loads it a second
time inside the call. The worker's limit is 600 seconds; a review with no write for 15 minutes is
failed on the next read (section 5).
