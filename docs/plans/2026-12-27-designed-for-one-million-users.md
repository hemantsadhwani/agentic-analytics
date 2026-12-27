# Plan: designed for one million users, near zero cost when idle

**Status:** the owner said yes to building on 27 Dec 2026. Stage 1 is built and tested offline (section 13). Not deployed.
**Size:** risky (money, sign-in data, infrastructure). Decision page: ADR-0044.

## 1. Goal
One Terraform setting, `capacity`, runs the same code at `demo` size or at `full` size.
`full` is sized for one million users. `demo` stays live, and all chat together spends at most $0.50 a day.

## 2. What is built, in order

| Step | Change | Files | Reuse |
|---|---|---|---|
| 1. One spend cap | Public chat, signed-in chat and reports add to one daily dollar counter. Prod $0.40 + dev $0.10 = $0.50 | `chat_limits.py`, `demo_api.py`, `session.py`, the report run, `infra/modules/app/api.tf`, `web.tf` | the conditional counter `store.add` |
| 2. Budget alert | AWS Budgets e-mail at 50, 80 and 100% of $80 a month, whole account. An alert only: billing data arrives late | `infra/budget_alert/template.yaml` (new, CloudFormation; section 8) | the alarm e-mail setting |
| 3. Backup model | Main model throttled, down or timed out: the same call goes once to DeepSeek V3.2. One try each, 12 s, so both fit in the 29 s | `providers/backup.py` (new), `providers/router.py`, `api.tf` | `BedrockConverseProvider`; its price row, so the cap counts it |
| 4. Answer cache | A repeated shared question is answered without a model call | `answer_cache.py` (new), `demo_api.py`, `session.py` | the state store for dev and tests; Valkey on prod (section 10) |
| 5. Capacity setting | `demo` or `full`; the numbers are in ADR-0044 | `infra/modules/app/capacity.tf` (new), `variables*.tf`, both envs | the existing limits |
| 6. Web firewall | WAF with a rate rule and two AWS managed rule sets, in `full` only | `infra/modules/app/waf.tf` (new), `cdn.tf` | the CloudFront distribution |

### Cache rules (step 4), because a wrong cache leaks data
- Cached: only checked answers built from data every user may see.
- Never cached: follow-ups, answers that used a person's saved words, restricted documents, refusals, errors.
- The key holds the question, the metric, the data version, the model and the release. New data or a new release: a new key.
- Each question has its own partition, so a popular day does not load one key. Expiry: 24 hours.

## 3. Proof
- `pytest -q`: a throttled main model gets its answer from the backup; two people never share a private
  answer; public plus signed-in questions together stop at the one cap.
- `terraform test` in `infra/modules/app`: `demo` equals today's limits; `full` gives the ADR-0044 numbers.
- No load test (owner's decision, 27 Dec 2026). So we say "designed for", never "tested at" or "serving".
- After a yes to deploy: every chip clicked on dev, then the usual prod approval. Dev and prod stay on `demo`.

## 4. Rollback
Backup model, cache and firewall each have an off switch. Promoting the earlier release brings back the old caps.

## 5. Out of scope
- Moving the sales data off its SQLite file: it is stage 5 of the lakehouse plan.
- Replacing Gemma 3 12B before it retires on 30 March 2027: its own benchmark.
- A second region, a customer-managed encryption key, EKS and AgentCore.
- Applying `full` anywhere. It also needs a higher Lambda limit on the account (400 today).

## 6. Needs the owner
- A yes to build steps 1 to 6 on the branch `scale-design-1m`.
- Later: he applies the budget alert stack (step 2) himself, and says yes to dev, then to prod.

## 7. This week

| Day | Work | Shown working by |
|---|---|---|
| Mon 28 Dec | Step 1, one spend cap. Step 2, budget alert | tests; the template validates |
| Tue 29 Dec | Step 3, backup model | a test where the main model is throttled |
| Wed 30 Dec | Step 4, answer cache and its invalidation (section 10) | privacy tests with two users; new data never returns an old answer |
| Thu 31 Dec | Steps 5 and 6, capacity setting and firewall; our own key; the per-agent dashboard | `terraform test` for both sizes |
| Fri 1 Jan | After a yes: deploy to dev, click every chip | the dev site |
| Sat 2 Jan | After a second yes: prod. Then the study page and the resume line | the prod site |

## 8. Terraform, CloudFormation or SAM
Terraform stays for the product: 142 resource blocks, two live environments and their tests already use it.
A rewrite would add risk and no capability. The budget alert (step 2) is a separate account-level stack, so it is
written in CloudFormation: `infra/budget_alert/template.yaml`.

## 9. Changed 27 Dec 2026: one serverless design, at most $40 a month
The owner's point: a long list of differences from an "enterprise version" makes the product sound like a demo. So the
real gaps are closed, not explained.

| Change | Monthly cost |
|---|---|
| Web firewall on in prod at both sizes, not only `full` | about $8 |
| Our own encryption key in AWS KMS, for the state table and the buckets | about $1 a key |
| Sales data and forecasts on Aurora DSQL. Its own plan exists (stage 5 of the lakehouse plan); needs his yes to come forward | about $0.55 at 1,000 questions |
| Long investigations as jobs: Step Functions runs the loop, one short Lambda for each step | about $5 at 1,000 investigations of 20 steps (estimate) |
| Storage today (S3 and ECR, whole account) | about $4 |
| Redis-compatible cache: ElastiCache Serverless for Valkey, 100 MB minimum at $0.054 per GB-hour, prod only | about $4 |
| A dashboard row for each agent, read from the trace lines already in the logs | about nothing |
| Model cap lowered from $1 to $0.50 a day, dev and prod together | $15 at most |

Total: about $22 to $25 before model use, and at most about $40 if the cap were hit every day. Deploys and evaluation runs are extra.
At full size, common totals must be stored ready-made: three full-scan queries a question would cost about $270 a day.

## 10. The cache, and how it is invalidated
- **Store:** ElastiCache Serverless for Valkey with a public endpoint (Valkey 9, IAM sign-in, TLS 1.3), so the functions
  need no private network. To confirm first: that Mumbai offers the public endpoint, and that Terraform can create it.
  If not, the same interface uses DynamoDB. If the cache is down, the product answers without it.
- **Two keys:** the exact question, then the structured request (metric, filters, period). Never by similar wording:
  2012 and 2013 look alike to a vector.
- **Every key holds** the data version, metric-definition version, document-index version, model, release and one cache
  number. A change makes a new key; nothing is searched for and deleted.
- **After new data:** one request computes and the others wait. The version is read at the start of an answer, so a slow
  answer is saved under the old version.

## 11. Found while checking
The Operations view writes a row and a trace for every answer under the one key `org` (`ops.py`). At 52 answers a second
that can pass the 1,000 writes a second one DynamoDB key takes. In `full`: split the key and save a sample of traces.

## 12. The owner's decisions, 27 Dec 2026 (they replace anything above that differs)
- **The data half is all AWS:** S3, Step Functions, Lambda, Glue tables, Athena. No Databricks in this product. This
  replaces ADR-0043 (written, never committed) and the Databricks stages of the lakehouse plan.
- **AWS WAF is in the ideal design only.** It is not built now, because of its fixed monthly cost. Step 6 is dropped.
- **Long investigations** run on Step Functions and Lambda, with every step saved in DynamoDB. Not on AgentCore.
- **AgentCore for one agent only:** the demand agent, over A2A, as a trial on dev next to the Lambda version. To prove
  first: A2A in Mumbai, and both tokens arriving. If it fails, the agent stays on Lambda.
- **Model gateway:** stays a module in the app. Add the backup model and a budget for each team.
- **MCP gateway:** in the design for shared tools; not built.
- **Agent sign-in:** unchanged (two tokens). The client secret moves from the Lambda setting to Secrets Manager.
- **Added to step 1 of the build:** split the trace key, and raise an alarm when a guardrail check is skipped
  (`chat.py` drops the error of `check_input` today, and the guardrail fails open).
- **At full size:** raise the guardrail limit (25 text units a second now, about 52 needed), and accept the company's own
  login tokens (Cognito charges $0.015 for each company user a month).
- **Before the cache:** the public endpoint needs Terraform AWS provider 6.73 or later. The repo pins 5.100, so the
  provider upgrade is its own change.
- All 21 decisions, approved by the owner on 27 Dec 2026, are on his design page (section 9).
- Expected cost (updated 27 Dec 2026, the owner's decision): about $12 a month plus model and guardrail use, about $33 at most.
  The Valkey cache (about $4) and our own key (about $1) run in `full` only, like the firewall. Where the tables above say otherwise, this line wins.
- A daily budget alert exists since 27 Dec 2026: `showcase-daily-1usd`, an e-mail when one day's cost passes $1, all services except the
  trading machines (EC2, VPC), S3 and tax. Made by hand with the CLI, not yet in code. Step 2's monthly alert is still to build.

## 13. Stage 1, as built (27 Dec 2026)

**What changed**

| Part | Built | Different from the plan, and why |
|---|---|---|
| One spend cap | `day_budget.py`: public chat, signed-in chat and reports add to one counter | Prod $0.30 and dev $0.20, not $0.40 and $0.10. Dev really spent $0.20 on test days, so $0.10 would stop our own tests. The total is still $0.50 |
| Backup model | `providers/backup.py`, for chat and reports, with an alarm | It also takes over when the main model is retired or not allowed |
| Skipped guardrail | a log line, a count and an alarm | |
| Trace key | eight partitions (`ops.py`, `shard_owner`) | |
| Expiry | threads, past questions and paused report runs: 90 days after the last use | Older rows get an expiry when they are next used |
| Agent view | a dashboard table: tasks, errors, seconds for each agent | |
| Client secret | `secrets.tf`, `secret_store.py`, switched off | Needs the bootstrap applied by an admin first |
| Size | `capacity.tf`: `demo` or `full`, and our own key at `full` | `full` was tested with a mock AWS only |
| Answer cache | `answer_cache.py`, off | Sales answers only; documents and forecasts change on their own. No waiting line for the same question: two model calls instead of one cost $0.0003. The server itself waits for the provider upgrade |

**Why:** each closes a gap the design page names, without a new fixed cost: two more alarms (about $0.20 a month for each
environment), and $0.40 a month for each secret once switched on.

**Found on the way, and fixed:** when a model call timed out, `converse_provider.py` failed with an `AttributeError`, because
AWS sets `response` to nothing on that error. The real reason was lost.

**Proof**
- `pytest`, offline, with the AdventureWorks data: 3,289 passed, 0 failed (before this work: 2,782 without that data).
- `terraform test` in `infra/modules/app`: 53 passed; `validate` passes for bootstrap, dev and prod.
- Real models, from a laptop: with Gemma forced to fail, DeepSeek answered two sales questions, for $0.0024.
- The agent table's query, run on prod's logs: it lists six agents, and read 2.7 MB.
- Not run yet: anything on dev or prod.

**Rollback:** `backup_model = ""` switches the backup off. Promoting the earlier release brings back the rest. An expiry
already written stays: DynamoDB deletes that row on its date.
