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
                       metric | knowledge graph roll-up from specs/entities.yaml broader links | time rule); describes
                       decisions already taken, never feeds back; a failed roll-up read drops the roll-ups, not the answer;
                       no metric in the question → documents route: documents (specs/documents.yaml, injection
                       screen) + embeddings (fake | Titan V2) + doc_index (FTS5 + vectors, RRF) + rag (cited, checked))
agentic_reporting/service.py   the agent service (ADR-0029): FastAPI on uvicorn, the HTTP edge only (typed requests, one
                       error shape, OpenAPI at /docs); wraps demo_api.Demo / cloud_api.CloudApp / web_api.Web unchanged;
                       tokens.py verifies Cognito access tokens IN the service (RS256, JWKS); chat core on one thread
                       per process (SQLite handles); /api/ask/stream = SSE progress, never tokens. One image
                       (infra/service/Dockerfile, Lambda Web Adapter) for Lambda or ECS Fargate. infra/service_evidence/ =
                       the Fargate stack (own VPC 10.40/16, local state): applied, evidenced, DESTROYED 7 Dec 2026
                       (docs/evidence/service_on_ecs.md). Live dev/prod chat Lambdas still run the zip.
                       Local runs need a venv with mcp>=2.3: the shared .venv-win pins mcp<2 for yantra, so use
                       ../.venv-ar (made 7 Dec 2026)
agentic_reporting/providers/   Provider protocol + fake, anthropic, bedrock, ollama
specs/                 report templates (YAML): sales_mbr, ops_weekly; metrics.yaml = governed metric definitions
skills/                reports as skills (ADR-0017): monthly-business-review, quarterly-business-review
forecasting/           demand forecasting (ADR-0010..0013, 0018): data checks, backtest, promotion gate, MLflow,
                       batch store read by the MCP server; the chat picks MCP tools, code checks the pick
finetuning/            the fine-tuning gate (ADR-0027)
agentic_reporting/store/   one state interface over four stores (ADR-0020); users, memory, isolation (0019, 0022)
infra/                 bootstrap/ (state bucket, OIDC, deploy role), modules/app + envs/dev + envs/prod (Terraform),
                       site/ (the web app), plan_guard.py, image_promote.py, smoke.py
samples/               SYNTHETIC data generators (seeded); *.sqlite are git-ignored;
                       load_adventureworks.py = Microsoft AdventureWorks DW (MIT), pinned commit +
                       sha256 per file, no customer PII; cache in samples/.cache/ (git-ignored)
eval/                  report_eval.py + schema_linking_eval.py + chat_eval.py + rag_eval.py + datasets/golden/*.json (CI gates;
                       chat_eval --fake needs samples/adventureworks.sqlite, CI downloads it);
                       chat_eval --provider bedrock-converse --model M = real chatbot benchmark;
                       model_bench.py = real Bedrock calls, picks the model by cost per passing report
                       (NOT a CI gate; results committed in eval/results/)
tests/                 pytest, offline only (fake providers, socket-patched private mode)
deploy/k8s/            CronJob (runs to the gate) + approver pod + PVC, kustomize
demo/site/ + infra/demo/   the OLD public demo (16 Nov 2026), DESTROYED 6 Dec 2026 (all 23 resources; its URL
                       https://dz5iavwk61oau.cloudfront.net is dead). Code kept as history only; never apply it again.
docs/                  architecture.md, adr/0001-0006 (0005 = schema graph: the graph holds the map, the warehouse holds the rows;
                       0006 = the chatbot: understand in code, ask when unsure, show the work; 0007 = why a knowledge
                       graph + the ontology layer: OWL/SKOS/SHACL/SPARQL built, Neo4j + Cypher built; 0008 = agents on
                       Kubernetes (EKS), models serverless on Bedrock, no GPU, AgentCore/ECS rejected, scheduling in-cluster,
                       Postgres checkpoints: DECIDED 26 Nov, not deployed); data/ = AdventureWorks
agentic_reporting/tracing.py   optional Langfuse tracing (extra [observe], ADR-0009): off unless
                       LANGFUSE_PUBLIC_KEY + LANGFUSE_SECRET_KEY are set; get_provider() wraps every model call as a
                       generation; report step = one trace, session = thread; fails open; AR_TRACE_CONTENT=0 drops text.
                       tests/test_tracing.py = real SDK, in-memory exporter. Not yet run against a live server
ontology/              GENERATED from specs/ by agentic_reporting/ontology.py (extra [ontology]: rdflib, pyshacl):
                       OWL classes, SKOS vocabulary, SHACL shapes. Never edit by hand: change specs/entities.yaml
                       or metrics.yaml, run `make ontology`; `make ontology-check` and CI job `ontology` fail on drift
agentic_reporting/graphdb.py   the same graph in Neo4j 5 (extra [graphdb]: neo4j driver + [ontology]): RDF → labelled
                       property graph, labels/types from the OWL TBox, loaded under a namespace label (default
                       :AgenticKG), idempotent; diff() = parity node by node and edge by edge; CypherKG = the
                       Cypher twins of the SPARQL helpers. AdventureWorks: 1,621 nodes, 3,105 relationships
agentic_reporting/text_to_cypher.py   governed text-to-Cypher: guard (no writes/CALL/apoc, known labels and
                       types, typed hops, bounded paths, only resolved names) + namespace scoping + read transaction,
                       timeout, row cap; eval/cypher_eval.py = 24 golden graph questions, answers from SQL
```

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
make graphdb graphdb-check         # Neo4j: load AdventureWorks + parity; + tests/test_graphdb.py (needs NEO4J_* env)
make eval-cypher                   # text-to-Cypher golden set, offline writer; CYPHER_ARGS="--provider bedrock-converse ..."
```

Neo4j: the connection comes only from `NEO4J_URI` / `NEO4J_USER` / `NEO4J_PASSWORD`; never commit a
password. Without them the server tests skip. Tests load into `TestKG*` namespaces and drop them; the
CLI and the eval use `:AgenticKG`. Built against Neo4j 5.26 Community, localhost only, auth on; keep
the env file outside the repo.

Run anything that could reach a model with `ANTHROPIC_API_KEY= LOGFIRE_TOKEN=` prefixed
(and `AR_TRACING=off` if Langfuse keys are in the shell)
unless a real call is intended. No key set = the offline `fake` provider.

## Rules

* **Claims discipline.** Every README claim is backed by a file or a test. If a claim has
  no test, say "shape" or "not yet" instead. Never call a demo a product.
* Data in `samples/` is synthetic and labelled so. Never commit real data or `.env`.
* Specs are code: new computation goes in the spec's SQL, never in a prompt.
* Generated SQL (ask.py) runs only over the tables the schema graph linked (SQLite authorizer); the
  fake SQL writer is hand-written SQL for the golden questions, so the offline eval proves the
  pipeline, not a model's SQL accuracy. Say so.
* Keep `check.py` deterministic. No LLM in the checker, ever.
* Ruff clean (`ruff check .`), tests offline. Commit messages end with the co-author line.
