# sales-control-tower (repo; Python package `agentic_reporting`): context for Claude

The GitHub repository was renamed from `agentic-analytics` on 30 Dec 2026; the old address redirects. The name stays, on purpose, in the
ontology's IRIs, label and file name (`data/ontology/`, `ontology/*.ttl`): an IRI is a name, not a link. It stays too in the sample PDFs'
author field and in records of past runs (`docs/evidence/`, `docs/examples/`, older ADR notes).

Public repo, and the ONLY home of this product (6 Dec 2026). It is the **Sales Control Tower**: a multi-agent system that watches
sales, explains what changed and proposes the next step; a person approves. Around it: a sales chat, reports, forecasts and
investigations. A model writes the words; a deterministic checker owns every number. Never build it in a second copy.

**State on 31 Dec 2026.** Prod and dev run release-340f3b1 since 31 Dec 2026: nothing new for a user, but the repository's new name in links and
titles, and a graph load that waits through Neptune's 502 ([record](docs/runbooks/prod_and_deploys.md#record-the-promote-of-31-dec-2026)). Live on prod: chat, reports, forecasts, investigations, the demand agent. **Since 29 Dec 2026 (release-103e845) also:**
the control tower, the action agent, the tickets server with Jira, the feedback record, versions and the release gate, long investigations, and the sales
pipeline with its warehouse ([what was done and measured](docs/runbooks/prod_and_deploys.md#record-the-move-of-29-dec-2026)). Dev runs the same release
([what was seen there](docs/runbooks/first_deploy_of_the_tower.md#record)). **Off on prod:** the improvement team. Its AWS half is on dev only. **Not run yet:** that team
and its planted-fault proof ([plan and record](docs/plans/2026-12-29-sales-control-tower.md)). The nightly feedback file has not been seen written yet.

**Deployed only from this repo by GitHub Actions** (role `aref-deploy` trusts this repo's
`main` and environment `prod`): prod https://d3qg87rr4x62it.cloudfront.net,
dev https://d1u48d0s5pms0q.cloudfront.net. Push to `main` deploys dev; "Promote to prod" (typed
`promote` + required reviewer) deploys prod. Runbooks: `docs/runbooks/`. AWS profile `agentic`,
ap-south-1. The bootstrap's local state is `infra/bootstrap/terraform.tfstate` (git-ignored, keep it).

## Where to start
Every folder has a README: what it is, where to start reading, its flow, one line for each file. Read that before the code.
- One case from the watcher to the ticket, file by file: [docs/guide/start_here.md](docs/guide/start_here.md).
- Which module is where, with sizes: [docs/CODEMAP.md](docs/CODEMAP.md) (generated).
- Why something is built as it is: `docs/adr/`. How it is run: `docs/runbooks/`. What was measured: `docs/evidence/`.

## Layout

```
agentic_reporting/
  agents/<agent>/        sales_chat  report  investigation  action  improvement
                         in each: agent.yaml, prompts/*.md, evals/gate.json, README.md, the code
  workflows/tower/       the control tower: watch.py (code), records.py (a case), steps.py (one function for each step)
  core/                  what they share: check.py, providers/, prompts.py, tracing.py, store/, budgets, sign-in,
                         feedback.py, release_record.py, demand_review/ (the caller's side of A2A)
  data/                  query.py, schema_graph/, ontology/, graphdb/, ingest/, doc_index.py, warehouse.py
  api/                   service/ (FastAPI), routes/ (one file for each group of addresses), web_api.py, cloud_api.py
demand_agent/            the second agent: another team's, deployed on its own, reached over A2A
forecasting/             the monthly forecast job, and its MCP server
sales_pipeline/          sales files through raw, silver and gold
eval/                    evals, datasets/, results/; recorded.py = recorded replies
specs/                   YAML: metrics.yaml, entities.yaml, investigate.yaml, tickets.yaml, documents.yaml, sales_tables.yaml, report specs
skills/                  reports as skills; investigate-a-change/ = the investigation team's rules, caps and prompts
web/                     the React console; web/csp.json = the ONE CSP
infra/                   Terraform: modules/app, envs/dev, envs/prod, bootstrap/; the deploy scripts
ontology/                GENERATED from specs/ (make ontology); never edit by hand
finetuning/              the question reader's data and training request
samples/                 sample data and its loaders; *.sqlite are git-ignored
tests/                   pytest, offline; folders mirror the code
docs/                    guide/, adr/, runbooks/, plans/, evidence/, data/
```

A module that grew too big is a package of the same name now (`chat/`, `session/`, `blocks/`, `forecast_chat/`, `followup/`, `text_to_cypher/`,
`agents/investigation/agents/` and `planner/`, `agents/report/graph/` and `render_html/`, `schema_graph/`, `ontology/`, `graphdb/`, `describe/`, `api/service/`,
`demand_agent/taskstore/`). Import from the package, not from the file inside.

## How the parts work

**The control tower** (ADR-0053). Two short Step Functions runs: `watch > open > investigate > review > propose > rules > wait_for_person`, then the run
ENDS. A person's yes starts `act`. Nothing waits inside AWS; a case waits in the state table and only goes forward.
- The watcher is code. Never call it an agent.
- Replay = a past month of the sample data, run again by the button. A replay case belongs to who pressed; it is gone after 7 days.
- The turn of the replay button is remembered for one hour; the warm-up uses up none. A limit closes a case as `stopped_by_limit`, never `failed`.
- Caps: $0.20 a day for all visitors together, $0.20 a day for each signed-in person; the product's daily budget above both.
- The 14 routes are named one by one in `infra/modules/app/tower.tf`; the service checks the token itself.
- After a change to `workflows/tower/views.py`: `python -m eval.tower_fixtures`, then `npm run gen` in `web/`.

**How agents talk** (ADR-0054). Typed state inside a team, MCP to a tool, A2A only to another team's agent, files to the improvement team.

**The action agent** (ADR-0055). Code picks the ticket, a model writes the title and the opening, code writes the part and the ask, six rules run, a person decides, one MCP tool opens it. Only the
tower's step role may open a ticket (`TICKETS_WRITERS`). Owners and limits: `specs/tickets.yaml`. The Jira secret is read by one function and never logged.

**Investigations** (ADR-0035). `gate.py` (code) > every split measured by code (`code_first.py`) > four specialists at once > `checker.py` (code) > at most one more
round > `writer.py`. The planner model plans only when no part stands out (`rules.yaml` `planner`, `INVESTIGATE_PLANNER`). Switches: `INVESTIGATE_ENABLED`, `PLANNER_MODEL`.
The long form (`agents/investigation/long/`, ADR-0049) is a Step Functions job: on dev since 28 Dec 2026, live on prod since 29 Dec 2026.

**The demand agent** (ADR-0036). Two Lambdas on the forecast job's image. Two tokens on a person's request; the tower asks as itself with the scope
`review.request.tower`. "Keep" and "watch" end by themselves; "re-evaluate" waits for a demand planner, never the asker. `contracts.py` is frozen (version 1).

**The chat** (ADR-0006). Code finds names, dates, metric and tables; a model writes one SELECT; `sql_guard.py` checks each join and filter; the
numbers in the answer are checked. Other routes: forecasts (MCP), names (Cypher on Neptune, ADR-0030), documents (S3 Vectors, ADR-0041).
`corrections.py` notices "no, I meant ..." and leaves a feedback signal. Never say that the product learns from its users.

**The question reader** (ADR-0032): a tuned Nova Micro reads questions that word matching gives up on. Its prompt is locked: the model was trained on it.

**Documents** (ADR-0038). land > parse > describe > chunk > check > index. A number read from a picture needs a second source. The screen (ADR-0048) is built and
off; its sealed set is spent, so a change of its question needs a new set. A changed text of our own needs a verdict in `specs/screened_texts.json`; a held one
needs a PERSON's release (`eval/own_texts.py`): never give it yourself, never re-run until it passes.

**Sales data** (ADR-0047, ADR-0050). `specs/sales_tables.yaml` is the contract, read by the code AND by Terraform; after a change:
`python -m sales_pipeline contract --write`. Models write SQLite's SQL; `data/postgres_sql.py` translates it for Aurora DSQL. On dev since 28 Dec 2026, live on prod since 29 Dec 2026.

**Tracing** (ADR-0037). OpenTelemetry with its GenAI names, as log lines (`AR_TRACE_EXPORT=log`) or to CloudWatch (`otlp`); `AR_TRACING=off` wins. No text in spans
unless `AR_TRACE_CONTENT=1`. `jsonlines.py` is the ONE writer of log lines. `/ops` shows the last 24 hours, with no text and no user id.
Text model calls carry a stamp: agent, prompt name, prompt hash, release (`core/stamps.py`, ADR-0057). Screening a document, reading pictures and scans, and
embeddings carry none (`CALLS_WITHOUT_STAMP` in `core/agent_cards.py`).

**Money.** One dollar cap a day for everybody (`core/day_budget.py`; set in `infra/envs/*/main.tf`), then limits for each person (`chat_limits.py`) and each run (`budget.py`).

**What Terraform cannot do here:** `infra/document_index.py` makes the S3 Vectors index, `infra/neptune_graph.py` the graph session, both before the plan.

**Models:** Amazon Bedrock in Mumbai: Gemma 3 12B, DeepSeek V3.2, Titan embeddings; the tuned reader runs in us-east-1. Which region for what: ADR-0042.

## Commands

```
pip install -e ".[all]"             # every extra (forecasting, MLflow); on Windows set PYTHONUTF8=1
# samples/adventureworks.sqlite must come from the current loader (it has FactSales).
make samples test lint eval        # all offline, $0 (the full suite takes over 10 minutes)
python -m pytest tests/<folder>    # tests/ mirrors the code: tests/workflows/tower for the control tower
python -m eval.tower_eval --fake   # the whole control tower offline; also action_eval, release_gate, improvement_proof
python -m agentic_reporting.core.release_record           # write the release record after a change of a prompt, model, skill or spec
python -m agentic_reporting.core.release_record --check   # what CI asks: no output and exit 0 when it is today's
make demo                          # pauses at the gate; prints the thread
make resume THREAD=<t> DECISION=approve
make list                          # audit rows + open threads
make demo-private                  # needs `ollama serve`; exits 0 with a hint if absent
make demo-ask                      # question → schema graph → SQL → rows (fake SQL writer answers the 10 golden questions only)
make demo-chat Q="..."             # the chatbot on AdventureWorks (fake = golden questions only; PROVIDER=bedrock-converse)
make graphdb graphdb-check         # load AdventureWorks + parity; + tests/data/test_graphdb.py (NEPTUNE_GRAPH_ID or NEO4J_* env)
make eval-cypher                   # text-to-Cypher golden set, offline writer; CYPHER_ARGS="--provider bedrock-converse ..."
```

Graph server: `NEPTUNE_GRAPH_ID` (+ AWS creds, e.g. AWS_PROFILE=agentic) = Neptune, the deployed store; else
`NEO4J_URI` / `NEO4J_USER` / `NEO4J_PASSWORD` = Neo4j (CI only; never commit a password). Without either the
server tests skip. Tests load into `TestKG*` namespaces and drop them; the CLI and the eval use `:AgenticKG`.
A query on a graph session needs StartGraph too (it wakes the compute). Neptune checks no tags on queries.

Run anything that could reach a model with `LLM_PROVIDER= LOGFIRE_TOKEN=` prefixed
(and `AR_TRACING=off` if `AR_TRACE_EXPORT` is set in the shell)
unless a real call is intended. No `LLM_PROVIDER` = the offline `fake` provider.

**Recorded replies.** `REPLY_STORE=file:///C:/replies python -m eval.<name> ...` keeps each real model reply once and reads it back after that. For evals only: the
deployed product refuses to start with it. Not the same as the tower's replay button.

**Environments.** Local runs need `mcp>=2.3`. Anything that writes to `web/` types: `npm run gen` in `web/`, checked by CI.

## Rules

* **Prompts are files:** `agents/<agent>/prompts/<name>.md`, loaded at the top of a module with `prompts.load("<agent>", "<name>")`. No prompt text in Python. Do not put a
  README into a `prompts/` folder: every `.md` there is a prompt.
* **Every agent has an `agent.yaml`** (template: `docs/guide/agent_yaml_template.yaml`): job, owner, pattern, models, prompts, tools, limits, tests. `core/agent_manifest.py` checks it.
  `limits.cost_usd` is a number only where code stops the run at it, else `none` with a comment that says what applies.
  Change the file with the code.
* **The release record is committed** (`agentic_reporting/release_record.json`). Change a prompt, a model, a skill or a spec, a comment in a spec too, and write it again. CI fails otherwise.
* **A release must pass the gate** before prod: `agents/<agent>/evals/gate.json`, 36 questions on the real models, at most $0.10. A failure that people met becomes a new question.
* **Three kinds of commit, never mixed:** delete only, move only, change. A move changes no line but imports and paths.
* **Feedback holds codes, never text.** A new signal or reason goes into `core/feedback_record.py`.
* **Words:** the watcher is code; the product is not called "live" where it is not deployed; "replay" is the button, "recorded replies" are for tests.
* **A README in every code folder.** A new file gets its line there in the same change.
* **Claims discipline.** Every README claim is backed by a file or a test. If a claim has
  no test, say "shape" or "not yet" instead. Never call a demo a product.
* Data in `samples/` is synthetic and labelled so. Never commit real data or `.env`.
* Specs are code: new computation goes in the spec's SQL, never in a prompt.
* Generated SQL (ask.py) runs only over the tables the schema graph linked (SQLite authorizer); the
  fake SQL writer is hand-written SQL for the golden questions, so the offline eval proves the
  pipeline, not a model's SQL accuracy. Say so.
* Keep `check.py` deterministic. No LLM in the checker, ever (the same for `agents/investigation/checker.py`).
* In the chat, an investigation starts only from the two AG-UI routes (`/api/agui`, `/api/me/agui`): only they set
  the internal `"investigate": True`; every other route and handler drops it. The control tower asks the team directly,
  through `agents/investigation/change.py`.
* The two agents share no code path: nothing under `agentic_reporting/` imports `demand_agent`, and `demand_agent`
  imports from `agentic_reporting` only `tokens`, `identity`, `providers`, `tracing`, `jsonlines`, `prompts`, all in `core/` (`tests/demand_agent/test_demand_boundary.py`). They
  agree through `contracts.py` alone; a change there is a new contract version.
* The demand agent's verdict is code, never a model; nothing the agent says enters a prompt on the sales side.
  `tests/demand_agent/test_demand_interop.py` runs the real client against the real agent in one process: keep it passing.
* A file packed for an image is `rw-r--r--` (`READABLE` in both `infra/package_*_source.py`): Lambda does not run
  as root. A new function on an image is not tested until a deploy step has called it: the pipeline function
  answers `{"check": "imports"}` for that.
* The house standard (ADR-0039; golden-rules skills, especially python-style): `make lint` passes, which is
  `ruff check .` with `ruff.toml` (no new `noqa` or per-file ignore without its reason) plus the code map check
  (functions and modules over the limits may shrink, never grow; commit the regenerated `docs/CODEMAP.md`).
  Tests offline. Commit messages end with the co-author line.
