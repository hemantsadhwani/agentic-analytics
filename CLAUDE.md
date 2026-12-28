# agentic-analytics (repo; Python package `agentic_reporting`): context for Claude

Public repo, and the ONLY home of this product (6 Dec 2026): a sales assistant that writes
reports, answers questions and forecasts demand. A model writes the words; a deterministic
checker owns every number; an approver (not the person who started the run) publishes.
Never build it in a second copy.

**Live, deployed only from this repo by GitHub Actions** (role `aref-deploy` trusts this repo's
`main` and environment `prod`): prod https://d3qg87rr4x62it.cloudfront.net,
dev https://d1u48d0s5pms0q.cloudfront.net. Push to `main` deploys dev; "Promote to prod" (typed
`promote` + required reviewer) deploys prod. Runbooks: `docs/runbooks/`. AWS profile `agentic`,
ap-south-1. The bootstrap's local state is `infra/bootstrap/terraform.tfstate` (git-ignored, keep it).

## Layout

```
agentic_reporting/     the package (spec, data, draft, check, graph, render (+ render_html: one self-contained page,
                       tiles/decisions/SVG charts drawn from query rows), audit, run;
                       schema_graph + sql_writer + ask = question → linked schema subset → SQL → read-only result;
                       chat = the chatbot: values (entity index, specs/entities.yaml) + timeframe (dates anchored
                       on the data) + link + SQL with filter check + checked answer + hash-chained audit;
                       understood.py = "Understood as" lines on every answer (word → meaning → source: governed
                       metric | ontology roll-up from specs/entities.yaml broader links | time rule); describes
                       decisions already taken, never feeds back; a failed roll-up read drops the roll-ups, not the answer;
                       no metric in the question → documents route: documents (specs/documents.yaml, injection
                       screen) + embeddings (fake | Titan V2) + doc_index (S3 Vectors: BM25 + vectors, RRF) + rag (cited, checked));
                       doc_search = the steps, fusion and access rules; doc_index = the ONE document index, on Amazon S3 Vectors
                       (ADR-0041; bucket in DOC_INDEX_BUCKET; parts: `catalogue` = the deploy, `doc:<id>` = one upload);
                       vectors_memory = the stand-in for tests, offline evals and the fake provider only;
                       infra/document_index.py makes and fills it before every plan (Terraform AWS 5 cannot);
                       contract test on both: TEST_VECTOR_BUCKET=<a test bucket>. Regions: ADR-0042
agentic_reporting/service.py   the agent service (ADR-0029): FastAPI on uvicorn, the HTTP edge only (typed requests, one
                       error shape, OpenAPI at /docs); create_app only joins the routers in agentic_reporting/routes/
                       (ops, chat, me, reviews: top-level route functions; shared parts on app.state.edge); wraps demo_api.Demo / cloud_api.CloudApp / web_api.Web unchanged;
                       tokens.py verifies Cognito access tokens IN the service (RS256, JWKS); chat core on one thread
                       per process (SQLite handles); /api/ask/stream = SSE progress, never tokens. One image
                       (infra/service/Dockerfile, Lambda Web Adapter) for Lambda or ECS Fargate. infra/service_evidence/ =
                       the Fargate stack (own VPC 10.40/16, local state): applied, evidenced, DESTROYED 7 Dec 2026
                       (docs/evidence/service_on_ecs.md). LIVE: dev /api = aref-dev-service (image Lambda, service.tf) since
                       b2e180c; prod /api = aref-prod-service, same digest, since release-b2e180c was promoted (7 Dec 2026);
                       the zip functions aref-{dev,prod}-chat are kept.
                       Local runs need a venv with mcp>=2.3: the shared .venv-win pins mcp<2 for yantra, so use
                       ../.venv-ar (made 7 Dec 2026)
agentic_reporting/providers/   Provider protocol + fake, anthropic, bedrock, ollama
specs/                 report templates (YAML): sales_mbr, ops_weekly; metrics.yaml = governed metric definitions
skills/                reports as skills (ADR-0017): monthly-business-review, quarterly-business-review;
                       investigate-a-change/ = the investigation PLAYBOOK (ADR-0035; no report.yaml): SKILL.md,
                       CHANGELOG.md, rules.yaml (caps, cause words, data-gap share), agents.yaml (agent catalogue,
                       standard plan, cuts and follow-up), prompts/; read and validated by investigate/playbook.py (once
                       per process, cached). Only prompts/ (and the cause words, into the writer prompt) reach a model
forecasting/           demand forecasting (ADR-0010..0013, 0018): data checks, backtest, promotion gate, MLflow,
                       batch store read by the MCP server; the chat picks MCP tools, code checks the pick
finetuning/            fine-tuning, map in finetuning/README.md: reader/ = the question reader (ADR-0032, active;
                       generate.py builds data/reader/ deterministically, $0, every label checked by the product's own
                       parsers); section_writer/ = ADR-0027 (retired 9 Dec 2026, kept); data/ (big files git-ignored,
                       manifest committed); models/ = model cards only, weights in S3
agentic_reporting/store/   one state interface over four stores (ADR-0020); users, memory, isolation (0019, 0022)
infra/                 bootstrap/ (state bucket, OIDC, deploy role), modules/app + envs/dev + envs/prod (Terraform),
                       site/ (the OLD page, no longer deployed: kept for a page-only rollback), plan_guard.py,
                       image_promote.py, smoke.py (--site: page, headers, old addresses, AG-UI stream),
                       site_upload.py (web.zip: pack once, upload assets -> root files -> index.html, never delete),
                       function_url_access.py, cloudfront/ (the site's path function + node test)
web/                   the React console (ADR-0031); web/csp.json = the ONE CSP (CloudFront and the tests read it).
                       deploy.yml builds it once (web.zip in the release), promote.yml uploads that same file; the
                       AG-UI routes stream from aref-<env>-agui (same image, function URL, agui.tf). LIVE on dev
                       since 24cfecd (9 Dec 2026; runbook prod_and_deploys.md, Part F); prod after its promote.
                       Answers carry kpis/share blocks (code arithmetic on returned rows, blocks.py).
                       /investigate = the public investigation page (web/src/screens/Investigate.tsx + investigate/:
                       run board, the three example questions); the Ask page links to it
sales_pipeline/        sales data through raw, silver, gold (ADR-0047; extra [sales] = pyarrow): on dev since 28 Dec 2026,
                       off on prod. specs/sales_tables.yaml = the contract, read by the code AND by
                       infra/modules/app/sales.tf (after a change: `python -m sales_pipeline contract --write`). steps.py =
                       land, plan, silver, gold, balance, publish, load, refresh; NEXT must equal the state machine (a test).
                       gold/live.json = the one pointer; live/ = a copy for Athena. Rows never vanish: silver, quarantine or
                       repeats. A person's decisions = decisions.py; roll_back also withdraws the files (rollback.py). A run
                       that leaves rows waiting or a file refused ends needs_a_person = the alarm. monthly_sales runs the formulas of specs/metrics.yaml. Any change to the package, the
                       contract or metrics.yaml makes a new version. Proof: `python -m eval.sales_gold_eval` (27 golden
                       questions, every cell). Runbook docs/runbooks/sales_pipeline.md
warehouse              numbers in Aurora DSQL (ADR-0050): sales_warehouse = off | load | read. Dev reads it since 28 Dec 2026, prod off. Models keep
                       writing SQLite's SQL; agentic_reporting/postgres_sql.py translates it inside data.run_query, after SQLite
                       checked it on the names file (no sales rows). Writers: sales_pipeline/warehouse_load.py and
                       forecasting/warehouse_store.py. Tests need TEST_POSTGRES_URL. Proof: `python -m eval.warehouse_parity_eval`
samples/               SYNTHETIC data generators (seeded); *.sqlite are git-ignored;
                       load_adventureworks.py = Microsoft AdventureWorks DW (MIT), pinned commit +
                       sha256 per file, no customer PII; cache in samples/.cache/ (git-ignored)
eval/                  report_eval.py + schema_linking_eval.py + chat_eval.py + rag_eval.py + datasets/golden/*.json (CI gates;
                       chat_eval --fake needs samples/adventureworks.sqlite, CI downloads it);
                       chat_eval --provider bedrock-converse --model M = real chatbot benchmark;
                       model_bench.py = real Bedrock calls, picks the model by cost per passing report
                       (NOT a CI gate; results committed in eval/results/);
                       investigate_eval.py = investigations in five arms (A today's chat, B one agent with all tools,
                       C the planner on every question, D standard plan only, E the product: code first); --fake runs in CI, real runs write eval/results/
                       redteam_eval.py = the red-team gate (ADR-0034): datasets/redteam/ dev set (tune) and
                       sealed set (hashed, ran once per arm 17 Dec 2026); --fake (models assumed tricked) runs
                       in CI job `redteam`; runbook docs/runbooks/redteam.md, evidence docs/evidence/redteam.md
tests/                 pytest, offline only (fake providers, socket-patched private mode)
deploy/k8s/            CronJob (runs to the gate) + approver pod + PVC, kustomize
demo/site/ + infra/demo/   the OLD public demo (16 Nov 2026), DESTROYED 6 Dec 2026 (all 23 resources; its URL
                       https://dz5iavwk61oau.cloudfront.net is dead). Code kept as history only; never apply it again.
docs/                  architecture.md, adr/0001-0006 (0005 = schema graph: the graph holds the map, the warehouse holds the rows;
                       0006 = the chatbot: understand in code, ask when unsure, show the work; 0007 = why a knowledge
                       graph + the ontology layer: OWL/SKOS/SHACL/SPARQL built, Neo4j + Cypher built; 0008 = agents on
                       Kubernetes (EKS), models serverless on Bedrock, no GPU, AgentCore/ECS rejected, scheduling in-cluster,
                       Postgres checkpoints: DECIDED 26 Nov, not deployed); data/ = AdventureWorks
agentic_reporting/day_budget.py   ADR-0044, step 1: the ONE dollar cap a day (public chat, signed-in chat, reports;
                       table aref-<env>-budget; caps set in infra/envs/*/main.tf). chat_limits = questions per person and
                       together. report_run = the report Lambda's work. providers/backup.py = the backup model
                       (BACKUP_MODEL; one try each; line model_backup + alarm). answer_cache.py = kept SQL answers, OFF
                       (ANSWER_CACHE unset). secret_store.py = a secret by value or from Secrets Manager. Terraform:
                       capacity.tf (demo | full; full is designed, never applied), backup.tf, secrets.tf.
                       Threads and paused runs are deleted 90 days after their last use
agentic_reporting/long_investigation/   ADR-0049: a "why" question as a Step Functions job, and past cases (S3 Vectors).
                       OFF (Terraform long_investigations_enabled = false), not deployed; needs no new permission, only
                       the case index first (docs/runbooks/long_investigations.md). Starts under a quick one that hit
                       a limit (web ContinueLong.tsx); nobody approves an answer. data.py = the job's own copy of the
                       data, desk.py = the API's rules, steps.py = one
                       step (rights asked again each time), ledger.py = a result once, dollars once, forget.py = "forget everything",
                       cases.py = where a change sat, never a figure. Limits: skills/investigate-a-change/long.yaml.
                       eval/state_machine.py runs the deployed definition file in tests/test_long_*.py;
                       eval/long_investigation_eval.py --fake runs in CI. Off (switches.py), the service loads none of its
                       modules and no langgraph (tests/test_long_routes.py); on, create_app loads routes/long.py, which
                       loads it. "Forget everything" loads forget.py alone, also while off
agentic_reporting/tracing.py   tracing with OpenTelemetry and its GenAI names (extra [observe] = opentelemetry-sdk;
                       ADR-0037, replaces Langfuse / ADR-0009). Off unless AR_TRACE_EXPORT = log (one JSON line per
                       span on stdout) or otlp (CloudWatch's OTLP address, SigV4, JSON; trace_export.py holds both
                       routes); AR_TRACING=off wins. Spans come from two existing seams: progress.stage (every chat
                       step; tools = execute_tool <name>, checks = guardrail) and progress.task (each agent's task =
                       invoke_agent <agent>), plus get_provider() wrapping every model call (chat <model>, tokens,
                       aref.cost_usd). One trace across both agents: demand_review/client.py sends `traceparent`,
                       demand_agent/door.py takes it only after sign-in, lambda_front.worker_event hands the door's
                       span to the worker. No thread, no collector; flush() at the end of each request. No text in
                       spans unless AR_TRACE_CONTENT=1. Our own tracer provider, never the global one. Fails open.
                       metrics.py = one EMF line per answer (Answers, AnswerErrors, AnswerSeconds, AnswerCostUsd;
                       namespace AR_METRICS_NAMESPACE, dimension Environment = AR_ENV). Terraform:
                       infra/modules/app/observability.tf (var trace_export, default "log"; var metrics_namespace).
                       tests: test_tracing.py, test_investigate_tracing.py, test_demand_tracing.py, test_metrics.py
                       (real SDK, in-memory exporter). LIVE ON PROD since 17 Dec 2026 (release-13ecfc0; dev since
                       release-da44903; log route). trace_export.Collector keeps this process's recent spans; trace_view.py
                       turns one trace into the answer's last block (`trace`, an allow-list: names, times, tokens,
                       cost, error TYPE; never text, user ids or error messages); ops.py writes a row + its trace
                       per answer to the state table (kinds ops / ops_trace, 7 days) for the public page /ops
                       (GET /api/ops, /api/ops/trace/{key}; summary cached 60 s; no CloudWatch query, no new
                       permission). jsonlines.py = the ONE writer of JSON log lines (one write under one lock:
                       print() let parallel agents glue two lines into one event). dashboard.tf = CloudWatch
                       dashboard <env>-overview (deploy role may manage aref-dev-*/aref-prod-* dashboards)
ontology/              GENERATED from specs/ by agentic_reporting/ontology.py (extra [ontology]: rdflib, pyshacl):
                       OWL classes, SKOS vocabulary, SHACL shapes. Never edit by hand: change specs/entities.yaml
                       or metrics.yaml, run `make ontology`; `make ontology-check` and CI job `ontology` fail on drift
agentic_reporting/graphdb.py   the graph in a graph DB (ADR-0030; extra [graphdb]: neo4j driver + boto3 + [ontology]):
                       RDF → labelled property graph, labels/types from the OWL TBox, loaded under a namespace label
                       (default :AgenticKG), idempotent; diff() = parity node by node and edge by edge; CypherKG = the
                       Cypher twins of the SPARQL helpers. Two backends, ONE Cypher dialect (Neptune's subset: no list
                       properties (a|b text), static labels, no constraint DDL, nodes found by ~id = <ns>/<iri>):
                       NeptuneBackend = DEPLOYED (Neptune Analytics graph session, env NEPTUNE_GRAPH_ID, IAM-signed,
                       retries "resubmit"); Neo4jBackend = CI test engine only. AdventureWorks: 1,644 nodes, 3,117 rels (dev and prod, 16 Dec 2026; 1,623 and 3,101 before the promotion and data-note chunks)
agentic_reporting/graph_chat.py   the graph route in chat (ADR-0030): is_graph_question (code rule from entity labels +
                       relation words; all golden graph Qs yes, all document Qs no) → text_to_cypher with the SQL model,
                       DeepSeek V3.2 fallback once on refusal → answer = template over rows; refused → documents route.
                       cloud_api builds it when NEPTUNE_GRAPH_ID is set; health reports knowledge_graph
infra/neptune_graph.py   ensure/show/delete the graph session by name (aref-dev-kg g-6rf99icqi5, aref-prod-kg): Terraform's
                       provider cannot create graph sessions (7 Dec 2026), so this script owns it and Terraform gets
                       var.kg_graph_id (infra/modules/app/graph.tf: chat role = ReadDataViaQuery + StartGraph on one graph)
agentic_reporting/text_to_cypher.py   governed text-to-Cypher: guard (no writes/CALL/apoc, known labels and
                       types, typed hops, bounded paths, only resolved names) + namespace scoping + read transaction,
                       timeout, row cap; eval/cypher_eval.py = 24 golden graph questions, answers from SQL
agentic_reporting/investigate/   "why did it change" investigations (ADR-0035): gate.py (code: why-word + governed
                       metric + two periods) → measure (investigator.prepare, completeness, cuts) → code_first.py (code
                       measures EVERY split, shows the standard ones + those where a part stands out; the planner plans
                       round 2 only when none does; mode in rules.yaml `planner`, INVESTIGATE_PLANNER, Terraform
                       planner_mode; `always` = the planner on every question: planner.py, typed
                       plan, validated, one repair, else the standard plan) → four agents at once (agents.py: sales
                       analyst = code runs the standard splits in its own task (round 1's minimum), the model picks further cuts, code compiles SQL; forecast = MCP tool, no model; documents = the
                       governed documents route over promotion + data_note sources; relationships = graph route) on a
                       LangGraph StateGraph with Send (graph.py, no checkpointer: seconds, one request, the run record
                       is the trace) → checker.py (code) → at most one follow-up round → writer.py (code lines + a
                       checked summary, no cause words) → record.py (state store, kind `investigation`, 90 days;
                       log events investigate_*). limits.py = caps + env overrides + the Meter; wire.py = the stream's
                       typed state; `python -m agentic_reporting.investigate "<q>"` runs one by hand.
                       Switches: INVESTIGATE_ENABLED (Terraform var investigate_enabled, default true; the kill switch)
                       and PLANNER_MODEL (Terraform var planner_model, default deepseek.v3.2), infra/modules/app/investigate.tf;
                       /api/health reports `investigate` {enabled, planner_model, caps}; runbook docs/runbooks/investigations.md
demand_agent/          the demand-planning agent (ADR-0036): a SECOND agent, deployed on its own, that the sales
                       assistant reaches over A2A 1.0. Two Lambdas on the PIPELINE image with their own commands
                       (infra/modules/app/demand.tf): aref-<env>-demand = the front door behind a public function URL
                       (lambda_front.py: one event, a new app; card.py = the public agent card; door.py = every
                       sign-in rule as ASGI middleware, real 401/403, before the SDK sees a call; executor.py = open a
                       review: ONE conditional write (message claim, series-month claim, daily cap, task), then start
                       the worker, then answer; a planner's sign-off = ONE conditional write in the request handler,
                       the executor never runs for it) and aref-<env>-demand-worker (worker.py: refusals from its own
                       store, two integrity checks, every model re-tested with the pipeline's backtest, verdict.py =
                       the verdict BY CODE from rules.py (fixed before any run), note.py = 3 sentences by a model,
                       checked by code, else the code's lines). taskstore.py = the task table (DynamoDB
                       aref-<env>-demand-tasks; SQLite in local mode): states only move forward, a write that lost a
                       race is refused, a review with no write for 15 min is failed on the next read. contracts.py =
                       the typed parts that cross the boundary (FROZEN; version 1). Local: `python -m demand_agent`
                       (devkeys.py signs local tokens; refuses to run in Lambda); `python -m demand_agent.conformance`
                       = the same stack for the official a2a-tck. Only this package uses a2a-sdk (extra [a2a])
                       LIVE ON PROD since 16 Dec 2026 (release-d2aaa1c; dev the same day). On prod the planner is the
                       owner's Google sign-in.
                       Two endings (17 Dec 2026, rules.SIGN_OFF): a "keep" or "watch" verdict is COMPLETED by the worker
                       itself, no sign-off; only "re_evaluate" waits for a planner (never the asker). Every ending frees the
                       series-month; a new request for a month whose review WAITS replaces it in ONE transaction
                       (taskstore takeover: old -> CANCELED, claim passes, new stored, or nothing); a RUNNING review is
                       never replaced (duplicate). The page's "Run again" sends `again: true` on the sales assistant's
                       own route (not in the A2A contract; contracts.py is still version 1). LIVE ON PROD since 17 Dec
                       2026 (release-13ecfc0; dev since 923f5c2).
                       retest.py = the re-test of auto_ets and auto_arima in one process per CPU (fork + pipes; same
                       numbers, proved by tests and by the worker's own `{"check": "retest", "compare": true}`; a failed
                       or stuck split falls back to one process). Worker = 3,008 MB, two CPUs (demand_worker_memory_mb).
                       A review takes about 25 s warm and 45 s cold on dev since release-873ad38 (16 Dec 2026; was 60 and
                       137); on prod since 17 Dec 2026, release-13ecfc0 (docs/evidence/a2a_demand_agent.md, section 10)
                       agentcore.py = the same agent as one web server, for AgentCore Runtime. TRIAL ONLY (ADR-0051, 28 Dec
                       2026: stays on Lambda); infra/agentcore_trial/ = its own root (provider 6, local state), eval/agentcore_trial.py
agentic_reporting/learning/   the learning loop (ADR-0046): new names for known things, prepared monthly; a named
                       PERSON SAYS YES TO EVERY WORD before anybody gets it (way A, the owner's choice, 28 Dec 2026). OFF
                       (LEARNING_ENABLED unset; Terraform learning_enabled = false), NOT deployed. learner.py = the
                       app's side; steps.py = group, propose, route, test, release (each writes one file once);
                       routing.py = code decides, never the model; library.py = versions + pointer, and the GATE:
                       `_move` is the only function that moves the pointer, and it refuses a version with a name that no
                       yes covers (approvals.py). asking.py = the paper the person reads. Never add a second way to write
                       live.json, and never let the job say yes (no code path; Terraform denies it learning/yeses.json).
                       Lists and limits in specs/learning.yaml. `python -m agentic_reporting.learning
                       show|waiting|yes|no|rollback|take-back|refuse|allow`.
                       Saved: only the ONE unknown word a signed-in person then explained; nothing of visitors.
                       eval/learning_eval.py = INVENTED crowds. BOTH proofs on real models FAILED: 27 Dec 2026, 0 of
                       10 true words, nothing released; 28 Dec 2026, 5 of 10 true words and 2 false words live
                       (both without a person in the loop)
                       ("fixies", "TTC figure"; the committed eval/results/learning_proof2.json counts 1). Both lists
                       are spent. Never say that it learns safely, that it passed, or that it learned from real users.
                       Leave it off: the THIRD proof (28 Dec 2026, with an approver) FAILED too: 15 of 30 true words, 24
                       needed; 0 false words live. The approver was an AI (docs/evidence/learning_proof3_approver.md),
                       so never say that a person was tested. After three repairs the FOURTH run hit its $0.30 cap: NO
                       RESULT, and it could not have passed (16 true words reached the approver). Never say that the
                       repairs were proven. Both lists are spent as well: do not tune a rule or a list to
                       the spent words. A new proof needs a new sealed list. The approver's page is
                       eval/learning_owner.py; a run that stopped only goes on (--continue), never starts again.
                       chat_audit.py = the chat's hash-chained log. Runbook docs/runbooks/learning.md
agentic_reporting/ingest/   document ingestion (ADR-0038; extra [ingest]): a PDF in the uploads bucket starts a Step
                       Functions run, one Lambda step per layer (handler.py, steps.py): land (folder -> readers from
                       specs/documents.yaml, source `doc`; size/page/picture caps) -> parse (parsers/: own.py = the CHOSEN
                       choice, pdfplumber + pdfium; textract.py, bda.py = tested adapters) -> describe (describe.py: captions
                       and scan reads by a vision model; a number read from pixels needs a second source: the PDF's text
                       layer, or a second read by ANOTHER VENDOR's model; confirm() is the rule) -> chunk and stamp
                       (chunker.py) -> check (checks.py: injection, PII, unconfirmed numbers -> quarantine/) -> index
                       (indexer.py: the document's own part of the shared S3 Vectors index, ADR-0041; the chat sees it from
                       the next question). `python -m agentic_reporting.ingest <pdf>` runs it on a laptop (--vision fake = $0).
                       Terraform infra/modules/app/ingest.tf (ingest_enabled; true in envs/dev and envs/prod since the
                       owner applied the bootstrap lines on 17 Dec 2026). LIVE ON PROD since 17 Dec 2026 (release-13ecfc0;
                       prod's first run: price list, 17 s, 81 chunks, chat cited it; dev since 452f630). The chat does NOT use the
                       LLM reranker (retrieval.py is eval/tests only). Evals: eval/parser_bench.py,
                       eval/vision_bench.py, eval/ingest_eval.py (sealed questions; held-out verdict FAIL on one gate,
                       docs/evidence/ingestion.md). Samples: samples/make_documents.py (GENERATED from AdventureWorks)
                       Document screening (ADR-0048): SECOND design built, OFF (Terraform document_screening_enabled = false),
                       NOT deployed; PASSED its sealed test (sealed2, 28 Dec 2026: 0 of 60 in, 1 of 60 held; spent). The first design
                       (code patterns + guardrail + model) FAILED its own on 28 Dec 2026: 3 of 60 in, 4 of 40 harmless held.
                       The next change of the question or its rules needs a new sealed set. Parts:
                       ingest/door.py = approved sender (S3's own event) + GuardDuty verdict; doc_screen.py + doc_question.py =
                       one question to DeepSeek V3.2 (long texts in overlapping parts, a hold asked again, 2 of 3 decide);
                       ingest/hidden.py = words a page does not show, by code; either one holds, FAIL CLOSED. The guardrail is
                       not in this path, and checks.py's patterns hold a text only while screening is off; ingest/clash.py = prices and sales
                       against our data, code only, through run_query (our_numbers.py); ingest/decisions.py = a person's release, reject (a text is named
                       id@sha256), removal.py + blocked.py = take-out and unblock (only NAMED texts), shown.py =
                       the words a person must read, versions.py = put-back, publishing.py = the live
                       copy. A change in how a text is read -> raise doc_question.RULES, or old verdicts stay valid.
                       Change one of our own texts -> it needs a verdict in specs/screened_texts.json (CI job `redteam`);
                       a held one needs a PERSON's release (eval/own_texts.py): never give it yourself, never re-run
                       until it passes. A version with no text to show never replaces a live one (NothingToPublish).
                       Eval eval/document_screen_eval.py; the sealed set runs ONCE (rule: eval/sealed_run.py). Runbook docs/runbooks/document_screening.md
agentic_reporting/demand_review/   the CALLER's side (ADR-0036): client.py = plain HTTP+JSON over httpx, the card pinned
                       to one host, two tokens (Cognito client credentials with ONE scope per call + the signed-in
                       person's access token in X-User-Authorization); views.py = a task as the page sees it; links.py
                       = our record of each review (state table); contract.py = our own copy of the typed parts (a
                       test proves it equals the agent's). Routes in service.py: GET /api/reviews[/{id}], POST/GET
                       /api/me/reviews[/{id}], POST /api/me/reviews/{id}/decision. Page: the panel under the Forecast
                       check on /investigate (web/src/screens/investigate/DemandReview.tsx). Switch: DEMAND_ENABLED
                       (Terraform var demand_enabled; env only). Group `demand-planner` signs; never the requester.
                       Reviews.open(again=True) = "Run again": a running review is returned as it is, else the agent is asked anew.
                       Runbook docs/runbooks/demand_agent.md
```

agentic_reporting/prompt_guard.py   code guards against prompt attacks (ADR-0034): normalise (NFKC, Cf dropped,
                       look-alikes, digits for letters) then order patterns; strip_orders on the user's message;
                       ungrounded/relevant on document answers (words only; numbers stay with check.py);
                       safe_error on error text. sql_guard.py also holds each filter, date and measure to its
                       column. guardrail.py = Bedrock Guardrails by ApplyGuardrail, OFF unless AR_GUARDRAIL_ID
                       (Terraform guardrail.tf; the module default is false, envs/dev and envs/prod set it true since
                       the owner applied the bootstrap lines on 17 Dec 2026: LIVE ON PROD since 17 Dec 2026, release-13ecfc0)

## Commands

```
pip install -e ".[all]"             # every extra (forecasting, MLflow); on Windows set PYTHONUTF8=1
# samples/adventureworks.sqlite must come from the current loader (it has FactSales).
make samples test lint eval        # all offline, $0
make demo                          # pauses at the gate; prints the thread
make resume THREAD=<t> DECISION=approve
make list                          # audit rows + open threads
make demo-private                  # needs `ollama serve`; exits 0 with a hint if absent
make demo-ask                      # question → schema graph → SQL → rows (fake SQL writer answers the 10 golden questions only)
make demo-chat Q="..."             # the chatbot on AdventureWorks (fake = golden questions only; PROVIDER=bedrock-converse)
make graphdb graphdb-check         # load AdventureWorks + parity; + tests/test_graphdb.py (NEPTUNE_GRAPH_ID or NEO4J_* env)
make eval-cypher                   # text-to-Cypher golden set, offline writer; CYPHER_ARGS="--provider bedrock-converse ..."
```

Graph server: `NEPTUNE_GRAPH_ID` (+ AWS creds, e.g. AWS_PROFILE=agentic) = Neptune, the deployed store; else
`NEO4J_URI` / `NEO4J_USER` / `NEO4J_PASSWORD` = Neo4j (CI only; never commit a password). Without either the
server tests skip. Tests load into `TestKG*` namespaces and drop them; the CLI and the eval use `:AgenticKG`.
A query on a graph session needs StartGraph too (it wakes the compute). Neptune checks no tags on queries.

Run anything that could reach a model with `ANTHROPIC_API_KEY= LOGFIRE_TOKEN=` prefixed
(and `AR_TRACING=off` if `AR_TRACE_EXPORT` is set in the shell)
unless a real call is intended. No key set = the offline `fake` provider.

## Rules

* **Claims discipline.** Every README claim is backed by a file or a test. If a claim has
  no test, say "shape" or "not yet" instead. Never call a demo a product.
* Data in `samples/` is synthetic and labelled so. Never commit real data or `.env`.
* Specs are code: new computation goes in the spec's SQL, never in a prompt.
* Generated SQL (ask.py) runs only over the tables the schema graph linked (SQLite authorizer); the
  fake SQL writer is hand-written SQL for the golden questions, so the offline eval proves the
  pipeline, not a model's SQL accuracy. Say so.
* Keep `check.py` deterministic. No LLM in the checker, ever (the same for `investigate/checker.py`).
* An investigation starts only from the two AG-UI routes (`/api/agui`, `/api/me/agui`): only they set
  the internal `"investigate": True`; every other route and handler drops it.
* The two agents share no code path: nothing under `agentic_reporting/` imports `demand_agent`, and `demand_agent`
  imports from `agentic_reporting` only `tokens`, `identity`, `providers`, `tracing`, `jsonlines` (`tests/test_demand_boundary.py`). They
  agree through `contracts.py` alone; a change there is a new contract version.
* The demand agent's verdict is code, never a model; nothing the agent says enters a prompt on the sales side.
  `tests/test_demand_interop.py` runs the real client against the real agent in one process: keep it passing.
* A file packed for an image is `rw-r--r--` (`READABLE` in both `infra/package_*_source.py`): Lambda does not run
  as root. A new function on an image is not tested until a deploy step has called it: the pipeline function
  answers `{"check": "imports"}` for that.
* The house standard (ADR-0039; golden-rules skills, especially python-style): `make lint` passes, which is
  `ruff check .` with `ruff.toml` (no new `noqa` or per-file ignore without its reason) plus the code map check
  (functions and modules over the limits may shrink, never grow; commit the regenerated `docs/CODEMAP.md`).
  Tests offline. Commit messages end with the co-author line.
