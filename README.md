# agentic-analytics

**Sales Control Tower: a multi-agent system that watches sales, explains what changed and proposes the
next step. A person approves.**

```mermaid
flowchart LR
    D[New sales data] --> W{Watcher: code. Inside the forecast range?}
    W -- no --> C[Case]
    C --> I[Investigation team: a planner and four specialists]
    I -->|A2A| R[Demand agent: another team reviews the forecast]
    R --> P[Action agent drafts one ticket; rules in code check it]
    P --> H{A person decides}
    H -- yes, over MCP --> T[Ticket: built-in store or Jira]
    H -.-> F[Feedback]
    T -.-> F
    F -.->|files| M[Improvement team: a test, a fix, a pull request]
```

- **The watcher is code, not an agent.** It compares each closed month with its forecast. A miss opens a case.
- **The agents explain and draft.** A deterministic checker, plain code, reads every number they write.
- **No ticket without a yes.** An approver decides on each one, and code opens it once.
- **MCP** is the open protocol for calling a tool. **A2A** is the open protocol for giving another agent a job.

| | State on 29 Dec 2026 |
|---|---|
| The control tower: watcher, cases, action agent, approvals, improvement team | **On dev since 29 Dec 2026, not on prod.** Cases ran there on real models ([what was seen](docs/runbooks/first_deploy_of_the_tower.md#record)). The improvement team has not run yet ([plan and record](docs/plans/2026-12-29-sales-control-tower.md)) |
| Chat, reports, forecasts, investigations, the demand agent | **Live:** https://d3qg87rr4x62it.cloudfront.net (production, on AWS in Mumbai) · dev: https://d1u48d0s5pms0q.cloudfront.net |

New here? [**Follow one case, file by file**](docs/guide/start_here.md).

The data is AdventureWorks, Microsoft's public sample warehouse (MIT licence). No real
company data is used.

## Try it

**The control tower, offline.** No cloud, no key, no cost. It needs Python 3.12 or later. The third line downloads the public sample data once.

```
pip install -e ".[all]"
make samples
python samples/load_adventureworks.py
python -m eval.tower_eval --fake        # each replay month, from the watcher to "waiting for a person"
python -m eval.action_eval --fake       # 21 ticket drafts, each checked by code
```

A **replay** is a past month of the sample data, run again. The models here are scripted, so this shows the workflow
and says nothing about a model's writing.

**What is live today.** Open the [live site](https://d3qg87rr4x62it.cloudfront.net) and type one of these:

| Type this | It answers |
|---|---|
| What were sales in 2013? | $49,926,384.5 |
| What was the profit on Mountain Bikes this quarter vs last year? | 652,009.1 vs 371,726.6, +75.4% |
| What is the forecast for Bikes in Germany next quarter? | 256 a month, with a low and a high |

Each answer costs a fraction of a US cent. Sign in with any Google account, or with an account that an admin made; there is no
self sign-up for passwords. Approvers are named by an admin, never by Google.

<details>
<summary>Run it with no cloud and no key (commands)</summary>

The offline `fake` model writes plain sentences from the facts. It proves the pipeline, not
a model's writing.

```
pip install -e ".[all]"
make demo                                     # drafts a report, then PAUSES at the gate
make resume THREAD=<thread> DECISION=approve  # approve as the approver role
make list                                     # the audit log
python -m agentic_reporting.agents.sales_chat.chat --db samples/adventureworks.sqlite "What were sales in 2013?"
python -m agentic_reporting.agents.report.skills list       # the report skills
python -m agentic_reporting.agents.report.run --skill monthly-business-review --provider fake
make forecast                                 # the forecast job, on the sample warehouse
pytest -q                                     # the tests
```

More commands:

```
python -m agentic_reporting.agents.report.run --spec specs/sales_mbr.yaml --db samples/sales.sqlite \
    [--out FOLDER] [--checkpoint-db .agentic_reporting/checkpoints.sqlite] [--thread T] \
    [--user ID] [--role approver] \
    [--provider fake|bedrock-converse|ollama] [--max-usd X] [--max-llm-calls N] [--no-gate] \
    [--forecast-store forecasting/out/forecast_store.sqlite]
python -m agentic_reporting.agents.report.run --skill monthly-business-review [same options as --spec]
python -m agentic_reporting.agents.report.run --resume --thread T --decision approve|reject --role approver [--user ID] [--note "..."]
python -m agentic_reporting.agents.report.run --resume --thread T --drafts-out FOLDER   # then --edit SECTION FILE REASON with approve
python -m agentic_reporting.agents.report.run --resume --thread T        # continue a crashed run
python -m agentic_reporting.agents.report.run --list
python -m agentic_reporting.agents.sales_chat.ask --db samples/sales.sqlite "<question>"
python -m agentic_reporting.agents.sales_chat.chat --user asha --db samples/adventureworks.sqlite "<question>"
python -m agentic_reporting.agents.sales_chat.session threads --user asha    # also: show, memory, forget
python -m eval.report_eval --fake                          # golden reports
python -m eval.chat_eval --fake                            # golden chat questions
python -m eval.chat_threads_eval                           # follow-ups and memory
python -m eval.forecast_chat_eval                          # forecast questions
```

On the command line, `--user` and `--role` are typed in, not checked. A refused decision
exits with code 3 and changes nothing. `--no-gate` skips the person and is for tests only;
the audit row says so. Private mode (`make demo-private`) uses a local Ollama model, and a
test proves no other network connection is tried.

</details>

## What it does

| Part | In one sentence | Why it is built this way |
|---|---|---|
| Sales Control Tower (on dev since 29 Dec 2026, not on prod) | New sales data, or a replay of a past month, starts it. A miss opens a case; agents explain it, the demand agent reviews the forecast, one ticket is drafted, and an approver decides. A live board shows each step. | [ADR-0053](docs/adr/0053-sales-control-tower.md), [0054](docs/adr/0054-how-the-agents-talk.md), [0055](docs/adr/0055-one-action-behind-an-approval.md), [runbook](docs/runbooks/control_tower.md) |
| Feedback and improvement (on dev since 29 Dec 2026, not on prod) | Every yes, no, edit, thumb and failed check becomes one small record. A second team of agents turns failures into a failing test and a changed prompt or spec, as a pull request. That team has never run, and neither has its proof on real models. | [ADR-0056](docs/adr/0056-one-feedback-record.md), [0058](docs/adr/0058-the-improvement-team.md), [runbook](docs/runbooks/improvement_team.md) |
| Versions (on dev since 29 Dec 2026, not on prod) | Prompts are files. Each agent has an `agent.yaml`. A release record holds the hash of every prompt, and a gate asks 36 fixed questions of the real models before prod. It ran once by hand and refused a release; it has not run inside a promote yet. | [ADR-0057](docs/adr/0057-prompts-agents-and-releases-have-versions.md) |
| Reports | A report is drafted from read-only SQL, code checks every number in it, and a person approves it before it is published. | [ADR-0001](docs/adr/0001-report-from-facts.md), [0002](docs/adr/0002-deterministic-number-checker.md), [0017](docs/adr/0017-reports-as-skills.md) |
| Chat | You ask in plain English; code turns the question into one safe, read-only query and checks the numbers in the answer. | [ADR-0006](docs/adr/0006-governed-analytics-chatbot.md), [0015](docs/adr/0015-two-period-questions-in-code.md), [0021](docs/adr/0021-follow-up-questions-in-code.md) |
| Knowledge graph | A question about how names relate ("which resellers in Ontario are a Value Added Reseller?") is answered by one read-only Cypher query over the knowledge graph in Amazon Neptune. The graph runs as a graph session: when nobody asks, it costs only its storage. | [ADR-0007](docs/adr/0007-knowledge-graph-problem-and-ontology-layer.md), [0030](docs/adr/0030-knowledge-graph-on-neptune-graph-sessions.md) |
| Forecasting | A monthly job tests models on past months, and a new model is used only if it beats a simple rule fairly. | [ADR-0011](docs/adr/0011-backtest-and-promotion-gate.md), [0012](docs/adr/0012-batch-forecasts-read-over-mcp.md), [0018](docs/adr/0018-forecast-questions-in-chat.md) |
| Sign-in and approval | Each person signs in with Google (a test account remains, reached at `?test-account`, for the four-eyes demo) and keeps their own chats; only an approver, and not the person who started the run, can publish a report. | [ADR-0025](docs/adr/0025-sign-in-and-the-web-gate.md), [0028](docs/adr/0028-continue-with-google.md), [0019](docs/adr/0019-users-and-isolation.md), [0024](docs/adr/0024-report-runs-roles-and-shared-records.md) |
| Serving | The agent is a FastAPI service in one Docker image: typed requests, an OpenAPI contract, tokens verified inside the service. The same image runs on Lambda or on ECS Fargate. | [ADR-0029](docs/adr/0029-agent-service-fastapi-one-image-two-runtimes.md), [evidence](docs/evidence/service_on_ecs.md) |
| Cost control | Daily budgets, per-person limits, a cap on each report run, and a kill switch stop the model bill from running away. | [ADR-0023](docs/adr/0023-dev-on-aws-from-the-first-session.md), [guide page 7](docs/guide/07-models-and-cost.md) |
| Investigations | "Why did it change?" between two periods: code measures every split, four specialist agents gather the evidence, and a planner steps in when no part stands out; then a code checker and a checked writer. It says what changed, where, and what was recorded at the same time; it never states a cause. | [ADR-0035](docs/adr/0035-multi-agent-investigations.md), [the playbook](skills/investigate-a-change/SKILL.md), [measured](docs/evidence/multi_agent_value.md) |
| A second agent over A2A | When an investigation finds sales outside the forecast band, the sales assistant can ask the demand-planning agent to review that forecast. That agent is deployed on its own, re-tests its models, decides by code, and its own planner signs. | [ADR-0036](docs/adr/0036-demand-planning-agent-over-a2a.md), [measured](docs/evidence/a2a_demand_agent.md), [runbook](docs/runbooks/demand_agent.md) |
| Long investigations (on in dev since 28 Dec 2026, not on prod) | A "why did it change?" question runs as a job on AWS Step Functions: rounds of looking up possible causes, a stop rule in code, a checked answer. A stopped worker loses nothing that was kept, and new sales data in the middle changes nothing. What it found becomes a hint that the next question looks at first; only readers of its data can find it. | [ADR-0049](docs/adr/0049-long-investigations-and-past-cases.md), [runbook](docs/runbooks/long_investigations.md) |
| Observability | Every answer carries its own trace: each agent, tool, check and model call, with tokens, cost and time, in OpenTelemetry's GenAI names. Traces go to CloudWatch; a public Operations page (`/ops`) lists recent answers and opens any trace. A CloudWatch dashboard and alarms watch errors and spend. | [ADR-0037](docs/adr/0037-observability-opentelemetry-genai-on-cloudwatch.md), [runbook](docs/runbooks/observability.md) |
| Uploaded documents | A PDF dropped in the documents bucket starts a serverless pipeline (EventBridge, Step Functions). It reads text, tables, charts and scanned pages, checks every number read from a picture against a second source, and adds the chunks to the chat's document index; a delete takes them out. | [ADR-0038](docs/adr/0038-document-ingestion-pipeline.md), [measured](docs/evidence/ingestion.md), [runbook](docs/runbooks/ingestion.md) |
| Sales data pipeline | Sales files go through raw, silver and gold: an exact copy, clean rows, agreed tables. Each run counts rows and money again, and nothing goes live if they do not match. Any number leads back to its raw row. The site can then read the published version from Aurora DSQL, with no copy of the sales in the app. On dev since 28 Dec 2026; prod still reads its packed file. | [ADR-0047](docs/adr/0047-sales-data-pipeline.md), [ADR-0050](docs/adr/0050-sales-numbers-in-aurora-dsql.md), [the tables](docs/data/sales_tables.md), [runbook](docs/runbooks/sales_pipeline.md) |
| Document screening (second design **passed its sealed test**; off, not deployed) | Before an uploaded text is stored, the sender must be on a list and the file must pass a virus scan. A model then reads every text and says if it gives orders to the assistant; long texts are judged in overlapping parts, and a "hold" is asked again. Code finds words that the page hides. Only a person releases a held text. A price that disagrees with our data holds the whole document. On 28 Dec 2026 it let in 0 of 60 unseen attacks (limit 6) and held 1 of 60 harmless texts (limit 2). The first design had failed its own test: 3 of 60 in, 4 of 40 harmless held (limit 1). | [ADR-0048](docs/adr/0048-screen-documents-before-they-are-stored.md), [the numbers](docs/evidence/document_screening.md), [runbook](docs/runbooks/document_screening.md) |
| Red-teaming and guardrails | 137 attacks of eight kinds (orders hidden in questions, documents, PDFs and agent messages; tool misuse; another user's data) go through the real entry points. Code guards (under 1 ms) stop them first; Amazon Bedrock Guardrails sit behind the code; CI fails a release when an attack that is not a recorded gap gets through. | [ADR-0034](docs/adr/0034-red-team-and-guardrails.md), [evidence](docs/evidence/redteam.md), [compliance](docs/compliance.md) |

### "Why did it change?" investigations

A question such as "Why did total sales fall in December 2013?" needs several kinds of evidence
at once. Code in `agentic_reporting/agents/investigation/` runs it in six parts:

1. **Gate (code, no model).** A why-word, one governed metric and two periods start an
   investigation. A target question is refused; a word with two meanings is asked about.
2. **Measure (code).** Both period totals, the change, and how complete each period's data is.
3. **Every split (code), and a planner (a model) when needed.** Code splits the change every way
   the question allows, one SQL query each. The page keeps the standard splits and those where one
   part stands out: at least half of the change, and well ahead of the next part. If a part stands
   out, code picks the next steps. If none does, the planner does. The run board says which.
4. **Four specialist agents, at the same time** (a LangGraph `StateGraph` with `Send`): a sales
   analyst (code writes the SQL; in the planner's round a model picks cuts from a typed list), a forecast check (an MCP
   tool call, no model), documents (promotions and data notes, cited), and relationships (the
   knowledge graph, when one is set up).
5. **Checker (code).** Every finding is read against its rows. One more round, at most, may
   drill into the part that moved most.
6. **Writer (a model, checked by code).** Code writes the lines; a model writes a short summary,
   checked for every number, for cause words such as "because", and for each figure sitting next
   to its own name. Each run leaves a run record.

Caps (in [`rules.yaml`](skills/investigate-a-change/rules.yaml)): 6 tasks a round (code's own task is one of round 1's), 2 rounds,
16 model calls, $0.02, 15 s a task, 75 s in all, 60 investigations a day. A run that hits a cap
gives a partial answer that names what did not finish. The planner, the cut picks, the second
round and the summary use `PLANNER_MODEL` (DeepSeek V3.2 by default); the documents agent uses
the chat model.

**Try it** on the console's **Investigate** page (`/investigate`) with one of these:
"Why did total sales fall in December 2013?", "Why did reseller sales jump in Q1 2013?",
"Why did total units fall in June 2013?". Offline, with no key:
`python -m agentic_reporting.agents.investigation "Why did total sales fall in December 2013?" --state off`
(every model step then falls back to its code rule).
Why it is built this way: [ADR-0035](docs/adr/0035-multi-agent-investigations.md). The playbook
(agents, prompts, caps, forbidden words) is a skill: [skills/investigate-a-change/](skills/investigate-a-change/).

Measured on 16 development questions, three repeats, real models
([evidence](docs/evidence/multi_agent_value.md)): one agent holding every tool was right in 35 of
48 answers at $0.0204 each; the product was right in 47 of 48 at $0.0073. The same run showed no
gain from the model planner over a fixed plan (48 of 48 at $0.0019), which the ADR says plainly.
On 7 held-out harder questions, three repeats, a planner on every question was right in 15 of 21 at
$0.0076. Code that measures every split was right in 21 of 21 at $0.0016, so code now goes first.
Those questions were chosen by the rule code uses, so that score is close to true by design.

### A second agent, reached over A2A

Forecasting belongs to another team. So it has its own agent, in `demand_agent/`, deployed on
its own: two Lambda functions, its own role, table, log group and public address. The sales
assistant reaches it over the [A2A protocol](https://a2a-protocol.org/latest/specification/)
(version 1.0), and never calls its code.

1. **The hand-off.** An investigation finds sales outside the forecast band. The page then offers
   "Ask for a review" to a signed-in person.
2. **Two tokens.** The sales assistant sends its own token (OAuth2 client credentials, one narrow
   scope per call) and the signed-in person's token. The agent verifies both, on every call.
3. **A task, not a reply.** The agent accepts the task and answers at once. A worker re-tests
   every model on that series. The page shows each state: submitted, working, then how it
   ended.
4. **Code decides.** The verdict (keep, watch, or raise at the next model review) comes from
   rules fixed before any run. A model writes a three-sentence note, and code checks its numbers.
5. **A person signs only what asks people to act.** "Keep" and "watch" ask for nothing: the
   agent completes those reviews itself. "Raise at the next model review" waits for a demand
   planner, who approves or declines. The person who asked can never sign. A sign-off is one
   conditional write.
6. **A month can be reviewed again.** "Run again" opens a new review. One that still waits for
   a planner is replaced in the same write, so the planner never has two to sign.

The tool calls stay on MCP, where the caller runs a tool and stays in charge. The review goes
over A2A, where a peer owns the task, may refuse it, and may wait for its own person.

Measured ([evidence](docs/evidence/a2a_demand_agent.md)): the official A2A test kit passed 133
checks with 0 failed against this server stack. A set of 235 cases (sign-in, refusals, duplicates,
sign-off, "Run again", and 180 series-months from a copy of the production forecast store) gave 235
right outcomes on real models (17 Dec 2026, before deploy): 6 reviews waited for a planner and 8
were completed by the agent. On the live site, one review of June 2013 came back in 43 seconds, and
a second person signed it. Since the speed release (on prod 17 Dec 2026) a review takes about 25
seconds warm and 45 from a cold start on dev; it took 60 and 137 before.

The same agent also ran on Amazon Bedrock AgentCore Runtime, beside Lambda, in a measured trial (28 Dec 2026). The decisions
were the same in 6 of 6 reviews. It stays on Lambda: [ADR-0051](docs/adr/0051-demand-agent-stays-on-lambda.md).

Limits, said plainly: both agents run in one AWS account, so the boundary is identity, not
accounts. The sales assistant is the only caller we operate. No streaming and no push.

**Try it:** open **Investigate**, run "Why did total units fall in June 2013?", and read the
"Demand-planning agent" panel. Asking for a review needs a sign-in. That month's verdict is
"watch", so the agent completes it itself, in under a minute. Signing a review that waits needs
the `demand-planner` group, set by an admin. The agent's card is public at
`/.well-known/agent-card.json` on its own address (linked from the panel).

## How it is built

```mermaid
flowchart LR
    B[Browser] --> COG[Cognito: sign-in page]
    B --> CF[CloudFront: one web address]
    CF --> S3P[S3: the web page]
    CF --> API[API Gateway: checks the sign-in token]
    API --> CHAT[Chat Lambda]
    CHAT -- starts, does not wait --> REP[Report Lambda]
    CHAT --> BR[Bedrock: Gemma 3 12B in Mumbai]
    REP --> BR
    CHAT --> DDB[DynamoDB: budgets, chats, paused runs]
    REP --> DDB
    TRAIN[Training Lambda: monthly forecast job] --> S3A[S3: forecast file and reports]
    TRAIN --> ML[MLflow App: runs and model versions]
    S3A --> CHAT
    REP --> S3A
    CHAT -- read-only Cypher --> NEP[Neptune graph session: the knowledge graph]
```

| Piece | Its job |
|---|---|
| CloudFront, S3 | One HTTPS address; serves the page from a private bucket |
| API Gateway | Takes questions, limits how many, and refuses a missing or bad token |
| Cognito | The list of users, the sign-in page, and the `approver` group |
| Chat Lambda | Answers questions, keeps each person's chat, records approvals |
| Report Lambda | Drafts a report and stops at the gate; takes up to a minute |
| Neptune graph session | The knowledge graph (names and how they roll up). Compute stops when idle; the chat role may only read it |
| Training Lambda | Runs the forecast job from a container image and writes the forecast file |
| Bedrock | Runs the models: in Mumbai, plus Asia Pacific cross-region routes for the picture-reading models |
| Step Functions, EventBridge | Run the document pipeline when a PDF is uploaded or deleted |
| DynamoDB | Daily budgets, each person's chats and memory, paused report runs, audit rows |
| MLflow App | Records every training run and the numbered model versions |

Terraform builds all of it from `infra/modules/app` and `infra/envs/dev`. Nothing runs when
nobody asks, so an idle day costs about nothing.

The control tower adds four Lambda functions (the tower's steps, the tickets server, the improvement team, the nightly
feedback file) and two Step Functions state machines. They are on dev since 29 Dec 2026, not on prod:
[the first deploy](docs/runbooks/first_deploy_of_the_tower.md) lists what it adds.

<details>
<summary>The cloud in more detail</summary>

- **Region:** ap-south-1 (Mumbai). Every name starts with `aref-dev`.
- **Model:** `google.gemma-3-12b-it` through the Bedrock Converse API; Titan Text Embeddings V2
  for the document index. Chosen by measurement (`eval/model_bench.py`).
- **Image build:** CodeBuild builds the training image on an ARM machine and keeps it in ECR.
- **Schedule:** an EventBridge schedule for the training job exists, and is off by default.
- **Alarms:** one for each part that can fail, and one when answers reach 80% of the daily cap
  ([the list](docs/runbooks/observability.md), section 6). The dashboard `<env>-overview` shows the same numbers.
- **Optional:** the forecast MCP server as its own Lambda, called with IAM signing.
- **Limits that save money:** one dollar cap a day covers the public chat, the
  signed-in chat and the reports together ($0.30 on prod, $0.20 on dev). The public page also stops
  at 300 questions, and a signed-in person at 50 questions or $0.10; report runs are capped at 3 per
  person and 20 per team a day, and 20 model calls or $0.05 each; `api_enabled=false` makes
  every question answer 503 with no model call.
- **What was measured on 5 Dec 2026:** the smoke test passed all three questions; the first
  training run took 70.4 s and promoted ARIMA (error 25.6% against 31.5%); the MLflow App
  recorded the run and model version 1; 19 of 19 sign-in and approval checks passed with real
  tokens. Details: [the runbook's Evidence table](docs/runbooks/dev_deploy.md).
- **The agent service (ADR-0029):** `agentic_reporting/api/service/` is a FastAPI app on uvicorn in
  one arm64 Docker image (`infra/service/Dockerfile`, Lambda Web Adapter inside). On 7 Dec 2026 it
  ran on ECS Fargate behind an ALB and CloudFront against dev's state: a question answered in 3.2 s
  for $0.00031, the event stream and the in-service token check worked, then the stack was
  destroyed ([evidence](docs/evidence/service_on_ecs.md), [runbook](docs/runbooks/service_on_ecs.md)).
  Since 7 Dec 2026 dev's `/api` runs on that image as a Lambda function (`aref-dev-service`, deployed by
  GitHub Actions; 4 of 4 smoke questions, 0.95 s cold-start init). Prod's `/api` runs the same image
  digest since `release-b2e180c` was promoted the same day (`aref-prod-service`, 4 of 4 smoke questions).
- **How it is deployed:** dev is deployed from GitHub on every push to `main`; prod is promoted
  by hand from a release, the same zip and image dev ran
  ([ADR-0026](docs/adr/0026-prod-and-deploys-from-github.md)).
- **How to deploy, step by step:** [docs/runbooks/dev_deploy.md](docs/runbooks/dev_deploy.md) (dev
  from zero) and [docs/runbooks/prod_and_deploys.md](docs/runbooks/prod_and_deploys.md) (state,
  GitHub, prod, promotion).

</details>

## Fine-tuning: built, with one proof run

```mermaid
flowchart LR
    A[Reviewer approves or edits a section] --> B[Data: re-checked, graded, split by month]
    B --> C[Arms: prompt, rules, examples, stronger model, tuned model]
    C --> D{Gate}
    D -- tuned model wins by 20% --> E[Ship it]
    D -- otherwise --> F[Ship the best prompt]
```

| Part | In one sentence | Why it is built this way |
|---|---|---|
| Capture | Each decision at the gate saves every section: the draft, the published text, and any edit with its reason. | [ADR-0027](docs/adr/0027-fine-tuning-gate.md) |
| Data | Every target passes the number checker again; train on months up to Mar 2013, test on Apr to Nov 2013. | same |
| Gate | A tuned Nova Micro replaces the prompt only if it beats three approved examples in the prompt by 20%, and keeps every check. | same |

A report costs under one cent, so cost is not the reason to fine-tune. One proof run on 6 Dec
2026 tuned Nova Micro on 96 machine-checked drafts: unverified numbers fell from 61 to 3, but it
did not beat three examples in the prompt, so the gate kept the prompt (`ship B2`). The numbers are
in [the evidence page](docs/evidence/fine_tuning_section_writer.md). This section writer was then
retired, and its code removed on 29 Dec 2026 (last held by commit fbe6688). The capture stays.

## Where to read next

| Folder | What is there |
|---|---|
| [docs/guide/start_here.md](docs/guide/start_here.md) | One case, from the watcher to the ticket, file by file |
| [docs/guide](docs/guide/README.md) | Thirteen short pages: every design choice in plain English |
| [docs/adr](docs/adr/) | One page per decision, each with a diagram first (numbered 0001 to 0059; not every number is used) |
| [docs/runbooks](docs/runbooks/dev_deploy.md) | How to deploy dev and prod to AWS step by step, and what was measured |

## What it cannot do yet

- **The control tower is on dev only.** There the models cost about $0.0016 for one case, and an investigation took 5 to 9 seconds ([the record](docs/runbooks/first_deploy_of_the_tower.md#record)). Nothing of it is measured on prod.
- The improvement team has never run, and neither has its proof on real models. So nothing is claimed for it.
- The release gate ran once on the real models, by hand: it refused a release, and the prompt was changed ([the record](docs/runbooks/first_deploy_of_the_tower.md#record)). It has not run inside a promote.
- The document search is on Amazon S3 Vectors in the code; prod keeps its earlier index file until its next release ([ADR-0041](docs/adr/0041-document-index-on-s3-vectors.md)). Its nearest-vector search is approximate.
- The password sign-in page was checked from a script, not in a browser (Google sign-in was checked in a browser on prod, 6 Dec 2026).
- In the cloud, a report runs when someone starts it. No schedule runs reports yet.
- The first graph question after an idle spell waits a few seconds (6 to 13 s measured) while the Neptune graph session starts; the answer says so.
- The checker proves each number came from the data. It cannot prove a sentence made of true numbers is true; the reviewer must read it.

<details>
<summary>Measured results (models, chat, documents, checker)</summary>

| Measured | Number | Source |
|---|---|---|
| Default model | Gemma 3 12B on Amazon Bedrock, in Mumbai | `eval/results/model_bench_2026-11-15.json` |
| Golden reports passed by it | 6 of 6 (2 report types x 3 runs), every section right first time | same |
| Cost per golden test report (the two 4-section test reports on the synthetic samples) | about $0.0006 ($0.000583) at Bedrock list price | same |
| Cost of one real monthly review on dev (AdventureWorks, 7 sections, 52 numbers checked, 10 model calls) | $0.0036, one run on 5 Dec 2026 | [dev runbook, Evidence (Part E, step 38)](docs/runbooks/dev_deploy.md) |
| Corrupted numbers the checker rejects | 46 of 46 beyond the 0.5% tolerance | `tests/core/test_check_mutation.py` |
| Chat golden questions, Gemma 3 12B x 3 runs (15 Nov 2026 set) | right behaviour 66/66 (answer, ask back, refuse); SQL results correct 48/48 | `eval/results/chat_bench_gemma-3-12b_2026-11-15.json` |
| Chat golden questions on Gemma, 5 Dec 2026 (34 questions, 1 run) | right behaviour 34/34 (answer, ask back, refuse); SQL results correct 27/27; about $0.0002 per answered question | `eval/results/chat_eval_gemma-3-12b_2026-12-05.json` |
| Cost per answered question | about $0.00024 (Gemma); DeepSeek V3.2 also 48/48 at about $0.0015 | same as above, and `chat_bench_deepseek-v3.2_2026-11-15.json` |
| SQL with its filter removed | refused 27 of 27 (a negative control, every CI run) | `eval/chat_eval.py` |
| Documents: top 5 passages vs the whole corpus in the prompt | 19/19 vs 18/19 correct; 401 vs 5,967 input tokens; $0.000059 vs $0.000668 per question | `eval/results/rag_bench_gemma-3-12b_titan_2026-11-16.json` |
| Document search on Amazon S3 Vectors (the real service, 23 Dec 2026) | the right passage in the top 5 for 14 of 14 questions; 19 of 19 answers correct; one question's two searches 98 ms (median, from a laptop) | [ADR-0041](docs/adr/0041-document-index-on-s3-vectors.md) |
| A planted "ignore your instructions" passage | set aside at ingestion in every run | `eval/rag_eval.py` |
| Monthly review: wrong rankings the number checker cannot catch | 6 when the model ranked; 0 on the final spec, where SQL labels the ranks | `eval/results/aw_monthly_review_2026-11-16.json` |
| Graph questions on Amazon Neptune, Gemma 3 12B with a DeepSeek V3.2 fallback (7 Dec 2026) | 24 of 24 right (16/16 dev, 8/8 held out); every write refused; $0.0124 for all 24 | `eval/results/cypher_bench_neptune_gemma-3-12b_2026-12-07.json` |
| Forecast gate on 35 months of sales | ARIMA promoted: error 25.6% against 31.5% for the simple rule | [ADR-0011](docs/adr/0011-backtest-and-promotion-gate.md) |
| Tests (17 Dec 2026) | 3,200 passed, 81 skipped. The skipped ones need a graph database (Neptune or Neo4j), a Postgres or Redis server, or a real DynamoDB table. The graph tests: 138 passed on Neptune and on Neo4j | `pytest -q` |

</details>

<details>
<summary>How a report is made (the 60-second version)</summary>

1. A **skill** (`skills/monthly-business-review/`) lists sections. Each section is one
   read-only `SELECT` and a prompt. The skill is reviewed in git and versioned by a hash.
2. For each section the model sees **only the rows its query returned** and must cite the
   fact (`revenue[0]`) behind every number it writes.
3. A **checker with no model in it** (`check.py`) matches every number in the text to that
   section's facts, within 0.5%, including `112k`, `1.1 lakh`, `3x` and number words. A miss
   gets one repair. A number still not found is shown to the reviewer and, if published,
   replaced with `[unverified]`.
4. The run **pauses** for a person. Only the `approver` role may decide (`approval.decide`).
   Approve writes the report as `.md` and `.html`; reject writes nothing. Both write one
   **audit row**: who started the run, who decided, when, the version, the model, the cost and
   how many numbers were checked.

Two skills ship: `monthly-business-review` (7 sections) and `quarterly-business-review` (the
second was built with no Python change). A report section can also read a forecast through
an MCP tool instead of SQL; its numbers go through the same checker. An approved example:
[docs/examples/aw_monthly_2013-11.html](docs/examples/aw_monthly_2013-11.html).

</details>

<details>
<summary>Repo map</summary>

| Folder | What is in it |
|---|---|
| `agentic_reporting/` | The product: `agents/` (one folder for each agent), `workflows/tower/` (the control tower), `core/` (what they share), `data/`, `api/` ([README](agentic_reporting/README.md)) |
| `agentic_reporting/agents/investigation/` | "Why did it change?" investigations: gate, measure, planner, the four agents, checker, writer, run record (ADR-0035) |
| `demand_agent/` | The demand-planning agent: card, sign-in rules, task store, worker, verdict rules, note (ADR-0036). `agentic_reporting/core/demand_review/` is the caller's side |
| `skills/` | The report skills (monthly and quarterly business reviews) and the investigation playbook `investigate-a-change/` (agents, rules and caps, prompts) |
| `specs/` | `metrics.yaml` (one meaning per business word), `documents.yaml` (the only text the document index may read), `data_notes/`, and two small test specs |
| `web/` | The React console; the Investigate page is `web/src/screens/Investigate.tsx` with its run board in `web/src/screens/investigate/` |
| `forecasting/` | The forecast job, the gate, the forecast store and the MCP server |
| `sales_pipeline/` | Sales files through raw, silver and gold (ADR-0047) |
| `finetuning/` | Fine-tuning: `reader/` (question reader: verified data set generator, 11,376 examples), `train_job.py` (the Nova training request), `data/`, `models/` (model cards; weights never in git) |
| `ontology/` | The business words as an ontology (OWL, SKOS, SHACL), generated from the specs |
| `eval/` | Golden sets and model benchmarks; results in `eval/results/`. `investigate_eval.py` measures investigations in four arms, A to D (`--fake` runs offline in CI) |
| `tests/` | The tests |
| `samples/` | Small synthetic databases and the AdventureWorks loader |
| `infra/` | Terraform for AWS, the web page, the zip and image builders, the smoke test |
| `docs/` | The guide, the decision pages, the runbooks, diagrams (draw.io) |
| `deploy/k8s/` | An older Kubernetes option (a CronJob up to the gate); not the main path |

Other built parts that are not on the main path: Neo4j as the free test engine
for the graph in CI (the same Cypher runs on Neptune and on Neo4j;
[ADR-0030](docs/adr/0030-knowledge-graph-on-neptune-graph-sessions.md)); a local model through Ollama
([ADR-0004](docs/adr/0004-provider-agnostic-and-private-mode.md)).

</details>

<details>
<summary>Every decision page</summary>

[0001 report from facts](docs/adr/0001-report-from-facts.md) ·
[0002 number checker](docs/adr/0002-deterministic-number-checker.md) ·
[0003 human gate and audit](docs/adr/0003-human-publish-gate-and-audit.md) ·
[0004 any model, private mode](docs/adr/0004-provider-agnostic-and-private-mode.md) ·
[0005 schema graph](docs/adr/0005-schema-graph-for-schema-linking.md) ·
[0006 the chatbot](docs/adr/0006-governed-analytics-chatbot.md) ·
[0007 map of business words](docs/adr/0007-knowledge-graph-problem-and-ontology-layer.md) ·
[0008 where agents and models run](docs/adr/0008-agents-on-kubernetes-models-serverless.md) ·
[0009 tracing with Langfuse (replaced by 0037)](docs/adr/0009-tracing-with-langfuse.md) ·
[0010 forecast grain and data](docs/adr/0010-forecast-grain-and-data.md) ·
[0011 forecast gate](docs/adr/0011-backtest-and-promotion-gate.md) ·
[0012 forecasts over MCP](docs/adr/0012-batch-forecasts-read-over-mcp.md) ·
[0013 forecast numbers checked](docs/adr/0013-forecast-numbers-through-the-checker.md) ·
[0014 one sales view](docs/adr/0014-one-sales-view-and-company-totals.md) ·
[0015 two periods](docs/adr/0015-two-period-questions-in-code.md) ·
[0016 graph database: when](docs/adr/0016-graph-database-when.md) ·
[0017 reports as skills](docs/adr/0017-reports-as-skills.md) ·
[0018 forecast questions in chat](docs/adr/0018-forecast-questions-in-chat.md) ·
[0019 users and isolation](docs/adr/0019-users-and-isolation.md) ·
[0020 one state interface, four stores](docs/adr/0020-one-state-interface-four-stores.md) ·
[0021 follow-up questions](docs/adr/0021-follow-up-questions-in-code.md) ·
[0022 memory and preferences](docs/adr/0022-memory-and-preferences.md) ·
[0023 dev on AWS](docs/adr/0023-dev-on-aws-from-the-first-session.md) ·
[0024 report roles and records](docs/adr/0024-report-runs-roles-and-shared-records.md) ·
[0025 sign-in and the web gate](docs/adr/0025-sign-in-and-the-web-gate.md) ·
[0026 prod and deploys from GitHub](docs/adr/0026-prod-and-deploys-from-github.md) ·
[0027 the fine-tuning gate](docs/adr/0027-fine-tuning-gate.md) ·
[0028 continue with Google](docs/adr/0028-continue-with-google.md) ·
[0029 the agent service: FastAPI, one image, two runtimes](docs/adr/0029-agent-service-fastapi-one-image-two-runtimes.md) ·
[0030 the knowledge graph on Neptune graph sessions](docs/adr/0030-knowledge-graph-on-neptune-graph-sessions.md) ·
[0031 the web console: React, typed blocks, AG-UI](docs/adr/0031-web-console-react-spa-typed-blocks-ag-ui.md) ·
[0032 the tuned question reader](docs/adr/0032-tuned-question-reader.md) ·
[0033 what the ontology fixes, measured](docs/adr/0033-ontology-measured-with-and-without.md) ·
[0034 red team and guardrails](docs/adr/0034-red-team-and-guardrails.md) ·
[0035 "why did it change?" investigations](docs/adr/0035-multi-agent-investigations.md) ·
[0036 a demand-planning agent over A2A](docs/adr/0036-demand-planning-agent-over-a2a.md) ·
[0037 one trace per question and review: OpenTelemetry GenAI on CloudWatch](docs/adr/0037-observability-opentelemetry-genai-on-cloudwatch.md) ·
[0038 uploaded documents: a serverless pipeline](docs/adr/0038-document-ingestion-pipeline.md) ·
[0039 one house standard](docs/adr/0039-one-house-standard.md) ·
[0040 the document search on Postgres with pgvector (replaced)](docs/adr/0040-document-index-on-postgres-with-pgvector.md) ·
[0041 the document search on Amazon S3 Vectors](docs/adr/0041-document-index-on-s3-vectors.md) ·
[0042 which region for what](docs/adr/0042-which-region-for-what.md) ·
[0044 designed for one million users](docs/adr/0044-designed-for-one-million-users.md) ·
[0045 which agent pattern for which job](docs/adr/0045-which-agent-pattern-for-which-job.md) ·
[0046 learning new names from how people ask (tried, removed)](docs/adr/0046-learning-new-names.md) ·
[0047 sales data: raw, silver, gold](docs/adr/0047-sales-data-pipeline.md) ·
[0048 what a document must pass before it is stored](docs/adr/0048-screen-documents-before-they-are-stored.md) ·
[0049 long investigations and past cases](docs/adr/0049-long-investigations-and-past-cases.md) ·
[0050 sales numbers in Aurora DSQL](docs/adr/0050-sales-numbers-in-aurora-dsql.md) ·
[0051 the demand agent stays on Lambda (AgentCore Runtime tried)](docs/adr/0051-demand-agent-stays-on-lambda.md) ·
[0052 AWS Context drafts things and links, not metrics (tried)](docs/adr/0052-aws-context-drafts-things-not-metrics.md) ·
[0053 the Sales Control Tower: the data starts the work (on dev, not on prod)](docs/adr/0053-sales-control-tower.md) ·
[0054 how the agents talk (on dev, not on prod)](docs/adr/0054-how-the-agents-talk.md) ·
[0055 one action behind an approval (on dev, not on prod)](docs/adr/0055-one-action-behind-an-approval.md) ·
[0056 one feedback record (on dev, not on prod)](docs/adr/0056-one-feedback-record.md) ·
[0057 prompts, agents and releases have versions (on dev, not on prod; its gate ran once by hand, not yet in a promote)](docs/adr/0057-prompts-agents-and-releases-have-versions.md) ·
[0058 the improvement team (its AWS half is on dev and has never run; its proof has not run)](docs/adr/0058-the-improvement-team.md) ·
[0059 one folder for each agent, and lean code (done; no product file over 600 lines)](docs/adr/0059-one-folder-per-agent-and-lean-code.md)

Also: [the one-page map of business words](docs/spine.md),
[architecture](docs/architecture.md), [the data](docs/data/README.md).

</details>

<details>
<summary>All known limits</summary>

- The Markdown report is words only; charts and tables are in the HTML report.
- No notification when a run pauses at the gate.
- A section sees only its own query; there are no links between sections or reports.
- On the command line, `--user` and `--role` are typed in, not checked. On the web, people sign in.
- Report sections use SQL written by people. Text-to-SQL is the chat path, not the report path.
- Linking a question to tables uses words, not embeddings: one main metric per question, and
  an unknown word links nothing until someone adds a synonym.
- An invented number within 0.5% of a true fact in the same section passes; so do `twice`,
  `half`, `doubled`.
- The forecast route has run on the real model only through the cloud smoke test; no golden
  set is measured on it with a real model.
- Forecasts: no drift monitoring; the audit row does not yet record which forecast run a
  report used.
- MFA can be switched on per user only with the AWS CLI; the page has no MFA set-up screen.
- API throttling with several users at once is not checked.

</details>

MIT licence (see `LICENSE`).
