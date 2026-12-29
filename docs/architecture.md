# Architecture: how do the parts fit together?

**In one line:** The control tower, the reports and the chatbot share one database, and code checks the model on all three.

## The idea
There are three paths over one read-only database.
The control tower starts by itself: a month outside its forecast opens a case, and a person decides what happens.
A report runs fixed steps and pauses for an approver.
The chatbot links a question to tables and metrics in code. Then a model writes one query, and code guards it.
The tables in "More detail" show where each rule is enforced.

**State on 29 Dec 2026:** reports, chat, investigations and the demand agent are live. The control tower and the action
agent are live on prod since 29 Dec 2026 ([what was done and measured](runbooks/prod_and_deploys.md#record-the-move-of-29-dec-2026)). The improvement team's AWS half is on
dev only, and has never run.

## Picture

```mermaid
flowchart LR
    A[Report skill or spec] --> B[Run SQL read-only]
    B --> C[Model writes sections]
    C --> D[Number checker]
    D --> E[Approver decides]
    F[Question] --> G["Linker (no model)"]
    G --> H[Model writes SQL]
    H --> B
    N[New sales data] --> W["Watcher (no model)"]
    W --> I[Case: investigate, review, one drafted ticket]
    I --> B
    I --> D
    I --> E2[Approver decides] --> T[Ticket]
```

## The folders

| Folder | What is in it |
|---|---|
| `agentic_reporting/agents/` | One folder for each agent: its `agent.yaml`, prompts, tests and code |
| `agentic_reporting/workflows/tower/` | The control tower: the watcher, the case and its steps |
| `agentic_reporting/core/` | What the agents share: models, checker, guards, tracing, state, sign-in, budgets, feedback, versions |
| `agentic_reporting/data/` | Reading the data: queries, the schema graph, the ontology, documents |
| `agentic_reporting/api/` | The web edge |
| `demand_agent/`, `forecasting/`, `sales_pipeline/` | The second agent; the forecast job; the sales pipeline |

Each has a README that says where to start. One case through all of them: [start here](guide/start_here.md).

## How it works here
Paths are inside `agentic_reporting/`, but for `demand_agent/`.
- `workflows/tower/watch.py` finds the misses, and `steps.py` beside it carries a case. A person's yes starts a second, short run.
- `agents/action/` drafts one ticket and opens it over MCP, after the yes.
- `data/spec.py` and `agents/report/skills.py` load a report; only one read-only SELECT per section.
- `data/query.py` runs SQL read-only and caps results at 200 rows.
- `agents/report/graph/` wires the steps: queries, forecast fetch, drafts, checks, the approver's pause.
- `core/check.py` checks every number, with no model.
- `core/providers/` holds the model choices: fake, bedrock-converse, ollama.
- `data/schema_graph/` and `agents/sales_chat/sql_writer.py` turn a question into guarded SQL.
- `agents/investigation/` answers "why did it change?" with code first, four agents, and a planner when no part stands out (see "More detail").
- `demand_agent/` is a second agent, deployed on its own. The sales assistant asks it for a forecast review over A2A (see "More detail").

## Try it

```
python -m agentic_reporting.agents.sales_chat.ask --db samples/sales.sqlite "Which region had the highest net revenue last month?"
pytest -q tests/agents/report/test_spec.py tests/agents/report/test_graph.py tests/agents/sales_chat/test_schema_graph.py
```

## New words

| Word | Meaning |
|---|---|
| spec | A YAML file: per section, one SQL query and one writing instruction. |
| skill | A report as a folder under `skills/`, loaded into the same spec. |
| read-only | Can look, cannot change. |
| SELECT | The SQL command that reads data and changes nothing. |
| linker | Code that matches question words to metrics, tables and joins. |
| schema graph | A map of tables, columns, joins and metrics, built from metadata. |
| provider | The one piece of code every model call goes through. |
| module | One Python file with one job. |
| SQL | The language used to ask a database for data. |

<details>
<summary>More detail (open when you need it)</summary>

> The drawing just below is the first one, of the reports. The later parts have a section each.

```
 specs/sales_mbr.yaml ──► load ──► query_all ──► draft ⟲ ──► check ──┬──► repair ──► check
 (title + sections:        │        │   (one section   (regex +      │   (once, only the
  SELECT + prompt)         │        │    per step,      arithmetic)  │    failing sections)
                           │        │    Provider)                   │
          sha256(bytes) ◄──┘        ▼                                ▼
          = spec version     SQLite, read-only                      gate  ── interrupt() ──► human
                             (validate_sql + mode=ro                 │     PAUSED thread=<t>
                              + PRAGMA query_only)                   │     --resume --decision
                             facts {"revenue[0]": 33661.95}          │
                                                        approve ◄────┴────► reject
                                                           │                   │
                                                  render (unsupported →        │
                                                  [unverified], Sources)       │
                                                           │                   │
                                         publish reports/<spec>/<thread>.md (blob store)
                                                           │                   │
                                                           ▼                   ▼
                                         .agentic_reporting/
                                         ├─ checkpoints.sqlite: LangGraph checkpoints
                                         ├─ state.sqlite: audit, one row per decision
                                         └─ blobs/: reports/ and previews/  (ADR-0024)

 Provider (core/providers/): fake | bedrock-converse | ollama        Budget: --max-usd, --max-llm-calls
```

### Question to SQL: the schema graph (ADR-0005)

```
 SQLite metadata only                specs/metrics.yaml (governed metrics:
 (sqlite_master, table_info,          expression, grain, synonyms, owner)
  foreign_key_list; no rows)                 │
            │                                │
            ▼                                ▼
      build_schema_graph ──► networkx graph ──► .agentic_reporting/schema_graph.json
                               nodes: table · column · join · metric · term
                               edges: has_column · joins_on · derives_from · synonym_of
                                     │
 "Which region had the highest       ▼
  net revenue last month?" ──► link()  deterministic, no LLM
                               1 word overlap: names + synonyms → candidates
                               2 best metric, expanded along derives_from
                               3 shortest path over has_column/joins_on → join path
                               4 confidence (heuristic) ── < 0.5 ──► stop, no model call
                                     │
                                     ▼  LinkResult.subset(): linked tables, columns,
                                     │  join path, metric definitions. Nothing else.
                               write_sql()  ONE structured call (Provider)
                               → {sql, uses_metrics, rationale}
                                     │
                               guard: validate_sql (single SELECT, no writes)
                                      + uses_metrics ⊆ linked metrics ── fail ──► REFUSED
                                     │
                               execute(): query.run_query
                                 mode=ro + query_only + 200-row cap
                                 + SQLite authorizer: reads of linked tables only
                                     │
                                     ▼
                               rows (printed by `python -m agentic_reporting.agents.sales_chat.ask`)
```

### "Why did it change?": the investigation route (ADR-0035)

The chat has one more route, `investigate`. It starts only when two things hold: the switch
`INVESTIGATE_ENABLED=1` is set, and the request came through one of the two AG-UI routes
(`/api/agui`, `/api/me/agui`). Only those routes set the internal flag (`api/routes/chat.py`); the
buffered routes drop it. Without both, a "why" question gets the answer it got before.

```mermaid
flowchart LR
    Q[Question] --> G[Gate: code]
    G --> M[Measure: code]
    M --> S[Sales analyst: every split, by code]
    M --> F[Forecast check]
    M --> D[Documents]
    S --> C[Checker: code]
    F --> C
    D --> C
    C --> O{A part stands out?}
    O -->|yes: code picks| R2[One more round: drill, documents, relationships]
    O -->|no| P[Planner: model] --> R2
    R2 --> C2[Checker: code]
    C2 --> W[Writer: code lines + checked summary]
    W --> A[Answer + run record]
```

In LangGraph terms (`agents/investigation/graph.py`): `plan → work (one Send per task) → check →
follow_up → work2 (one Send per task) → check2 → write → record`. A round with no tasks skips
straight on. The tasks of one round run in parallel, up to 6 at once.

**What is code and what is a model decision.**

| Step | Code | Model |
|---|---|---|
| Gate (`gate.py`) | all of it: why-word, one governed metric, two periods; refuse a target question; ask about a tie | none |
| Measure (`investigator.prepare`, `completeness.py`, `cuts.py`) | both totals, the change, each period's completeness, a like-for-like figure when a source is missing | none |
| Code first (`code_first.py`) | measures every split; keeps the standard ones and those where a part stands out; plans round 2 itself when one does | none |
| Plan, in mode `always` only (`planner/`) | adds its own sales task with the standard splits to every plan (round 1's minimum, no model call); validates the plan, one repair, then the standard plan; copies the scope into every task | which agents to ask, and a plain ask for each (at most 5 tasks beside code's own) |
| Sales analyst (`agents/sales_analyst.py`, `cuts.py`) | runs the standard splits; checks the picks; skips a repeat; compiles and runs the SQL for each period; every share | which further cuts and drill-downs, from a typed list |
| Forecast check | an MCP tool call; inside or outside the band | none |
| Documents | finds the promotions and data notes that match the dates and channel | which passages to cite (the documents route, on the chat model) |
| Relationships | the graph route's guard; a template answer | the Cypher query (the graph route) |
| Checker (`checker.py`) | every finding against its own rows; one retry for a failed pick | none |
| Second round, when no part stands out (`planner.follow_up`) | turns the pick into a task; adds the playbook's minimum tasks | which mover to look at next |
| Writer (`writer.py`) | the lines, the headline, the data-gap lines, the forecast verdict when it can be compared; checks the summary's numbers, cause words and names | a summary of at most 3 sentences, from the lines only |

The planner, the cut picks, the second round and the summary use `PLANNER_MODEL`
(default `deepseek.v3.2`) when the product runs on Bedrock Converse (`investigator.planner_provider`).

**Where the caps live.** In the playbook, `skills/investigate-a-change/rules.yaml` (`caps:`).
`agents/investigation/limits.py` reads them and applies any environment override, and one `Meter` counts
model calls, tokens and cost across every thread of a run. It refuses a model call once the
calls, the dollars or the time are used up. A task that is late or refused is marked as not
finished, and the answer is `partial`.

**Why no checkpointer here.** A report run keeps LangGraph checkpoints because it pauses at the
gate and waits for an approver. An investigation does not: it lasts seconds,
inside one request, and never waits for a person. So it has no checkpointer
(`graph.build(checkpointer=None)`). Its durable trace is the run record: one item per run in the
state store (owner `org` on the public page, `u:<id>` when signed in; kind `investigation`;
kept 90 days; `agents/investigation/record.py`).

### Long investigations: the same team as a job (ADR-0049, live on prod since 29 Dec 2026)

The quick route above lives in one request. When it stops at a limit, the page offers to continue. The long one is a job on AWS Step Functions, and each
step is one short call of the function `aref-<env>-long`:

```
page -- /api/me/long* --> chat service -- StartExecution --> state machine
                               |                                                   | one step per call
                               v                                                   v
                         state table  <-- each step's result, once --  aref-<env>-long --> models
                               |                                                   |
                          past cases  <-------- after the answer ------------------+
```

The steps reuse the parts of the quick route: `prepare`, `code_first`, the planner, the agents, the
checker and the writer. What is new is around them, in `agentic_reporting/agents/investigation/long/`:

- `data.py` gives each job its own copy of the two data files, so new data never disturbs it.
- `steps.py` asks at every step: is the job wanted, and may this person read the data?
- `ledger.py` keeps each step's result once, and counts its dollars once.
- `rounds.py` and `judge.py` hold the stop rule. No model decides when to stop.
- `desk.py` is everything the API may do, with the owner from the token. Nobody approves an answer.
- `cases.py` keeps where a change sat, never a figure, and checks its readers twice.

`eval/state_machine.py` runs the definition file that Terraform deploys, so the tests stop a worker at
every write of the real order of steps.

### A second agent over A2A: the forecast review (ADR-0036)

The four specialists above share one deployment and one owner, so they exchange typed findings
in one process. Forecasting is different: it has its own role, image, data and schedule, and in
a company it belongs to another team. So it gets its own agent, and the two talk over A2A 1.0.

```
sales assistant (aref-<env>-service)                 demand-planning agent
  routes /api/reviews, /api/me/reviews      HTTPS      aref-<env>-demand         (front door, function URL)
  core/demand_review/client.py  ───────────────────────►     door.py: two tokens, 401/403
  plain HTTP+JSON, two tokens                           executor.py: ONE write, then start the worker
                                                      aref-<env>-demand-worker  (up to 600 s)
  reads the task again (GetTask)  ◄──────────────       re-test models → verdict by code → note
                                                      aref-<env>-demand-tasks   (DynamoDB)
```

| Part | What it does | Model |
|---|---|---|
| Card (`card.py`) | Public at `/.well-known/agent-card.json`: one skill, both bindings, the sign-in it needs | none |
| Door (`door.py`) | Verifies the agent's token and the person's token before the SDK sees a call; real 401 and 403 | none |
| Executor (`executor.py`) | Opens a review in one conditional write (message claim, series-month claim, daily cap, task), then starts the worker | none |
| Worker (`worker.py`) | Two integrity checks, every model re-tested with the pipeline's backtest | none |
| Verdict (`verdict.py`, `rules.py`) | Keep, watch, or re-evaluate, from rules fixed before any run | none |
| Note (`note.py`) | Three sentences; code checks every number, else the code's own lines | the chat model |
| Ending (`rules.py`, `worker.py`) | "Keep" and "watch": the agent completes the review itself. "Raise at the next model review": it waits for a planner | none |
| Sign-off | One conditional write in the request handler; group `demand-planner`; never the asker | none |
| Run again (`taskstore/`) | A finished review frees its month. A waiting one is replaced by the new one in one transaction. A running one is never replaced | none |

**Why the task is stored and dispatched.** A Lambda function freezes when it has answered. Work
left running in it would die. So the front door writes the task and hands it to a second
function; the caller reads the task again until it changes.

**Why the caller is plain HTTP.** Four calls do not justify the SDK and its dependencies in the
sales assistant. The protocol is the contract: `core/demand_review/contract.py` is the caller's own
copy of the typed parts, and a test proves it equals the agent's.

**The boundary in code.** Nothing under `agentic_reporting/` imports `demand_agent`, and
`demand_agent` imports from its `core/` only `tokens`, `identity`, `providers`, `tracing`, `jsonlines` and `prompts`
(`tests/demand_agent/test_demand_boundary.py`). Nothing the agent says enters a prompt on the sales side.

### The Sales Control Tower (ADR-0053, live on prod since 29 Dec 2026)

One case is two short runs of one AWS Step Functions state machine. Nothing waits inside AWS between them.

```
sales pipeline succeeded, or the replay button
        |
        v
first run    watch > open > investigate > review > propose > rules > wait for a person      then it ends
                              |            |          |
                              |            |          +-- agents/action: a model writes, code checks
                              |            +------------- the demand agent, over A2A
                              +-------------------------- agents/investigation, typed state in one process
        a person's yes (agents/action/desk.py: audit row, case, feedback)
        |
        v
second run   act ── MCP, signed with the step's own role ──► aref-<env>-tickets ──► built-in store or Jira
```

| Part | What it does | Model |
|---|---|---|
| Watcher (`workflows/tower/watch.py`) | Compares a closed month with its forecast; finds a source that stops early | none |
| Case (`records.py`, `store.py`) | One record that only goes forward; which ticket fits is code | none |
| Investigation (`agents/investigation/change.py`) | The team above, asked about a series and a month directly | as above |
| Draft (`agents/action/propose.py`) | The model writes the title and the opening, with one repair; code writes the part and the ask | the chat model |
| Rules (`agents/action/rules.py`) | Six rules, before a person is asked | none |
| Tickets server (`agents/action/tickets_lambda.py`) | Two tools; only the tower's step role may write | none |
| Feedback (`core/feedback.py`) | Every signal in one shape, no free text; one file a night | none |
| Improvement team (`agents/improvement/`) | Reads the files, writes a failing test and a fix, opens a pull request | Gemma 3 12B, DeepSeek V3.2 |

### Screening a document before it is stored (ADR-0048)

The second design is built, off and not deployed. It passed its sealed test on 28 Dec 2026: 0 of 60 attacks in, 1 of 60 harmless texts held. The first design had failed (ADR-0048). An order planted in a document is read again by everybody who
asks about it, so the pipeline stops it before the index.

```mermaid
flowchart LR
    U[Upload] --> D[Door: sender and virus verdict] --> P[Read and cut into texts]
    P --> T[Every text: a model question and a look for hidden words] --> C[Clash check on prices and sales] --> I[Index]
    D -. refused .-> R[Record says why]
    T -. held .-> H[A person: release or reject]
    C -. held .-> H
```

| Part | What it does | Model calls |
|---|---|---|
| `data/ingest/door.py` | Waits for two facts: who signed the upload (Amazon S3's own event) and GuardDuty's verdict | none |
| `doc_screen.py`, `screen_question.py` | One question to DeepSeek V3.2. A long text is judged in overlapping parts. After a first "hold", two of three answers decide. No reply, or the day's dollars spent, means the file fails and the last version stays | one per text, one per pair of neighbours, up to two more after a hold |
| `data/ingest/hidden.py` | Finds words that the page does not show, on a drawing of the page, and invisible characters | none |
| `data/ingest/clash.py` | Compares stated prices and sales with our data, read where the site reads it: the file or the warehouse | none |
| `data/ingest/decisions.py` | Release or reject a text named by its hash | a release reads the text with its neighbours |
| `data/ingest/removal.py`, `blocked.py` | Take a file out by its hash, block the texts a person names, unblock one | none, but the version that comes back is screened again |
| `data/ingest/versions.py` | Put an earlier version back; keep the history of decisions | a put-back is screened again |

### Modules of the reports and of question to SQL

| Module | Role |
|---|---|
| `data/spec.py` | YAML spec → Pydantic model; refuses anything but one read-only SELECT; `spec_version` = sha256 of the file bytes. |
| `data/query.py` | Runs a section's SQL read-only, caps rows at 200, flattens numeric cells into facts, collects years from date cells; optional table allow-list (SQLite authorizer). |
| `agents/report/draft.py` | One structured provider call per section; the prompt carries only that section's rows and facts. |
| `core/check.py` | Deterministic number checker and `redact`. |
| `agents/report/graph/` | The LangGraph `StateGraph`: nodes, routing, `interrupt()` gate, publish, audit writes. |
| `agents/report/render.py` | Markdown report: sections, `[unverified]` marks, Sources table, provenance footer. |
| `core/audit.py` | The audit log on the state store (owner `org`, kind `audit`, key = thread; ADR-0024), and one row for each decision about a case (ADR-0055). |
| `agents/report/approval.py` | `decide()`: the one door to the gate; approver role and the four-eyes rule. |
| `agents/report/run.py` | CLI: run, pause, resume, continue after a crash, list. |
| `core/providers/` | `Provider` protocol, Bedrock (Converse API), Ollama, `FactsFakeProvider`, `FabricatingProvider`, scripted `FakeProvider`. |
| `core/budget.py`, `agents/report/checkpoint.py` | Spend ceiling over the JSON state; the checkpointer (SQLite, or DynamoDB via `langgraph-checkpoint-aws`). |
| `data/schema_graph/` | Schema graph from SQLite metadata + `specs/metrics.yaml`; deterministic `link()`; JSON dump. |
| `agents/sales_chat/sql_writer.py` | `write_sql` (one structured call over the linked subset, guarded) and `execute` (read-only, linked tables only). |
| `agents/sales_chat/ask.py` | CLI: question → linked subset → SQL → rows. |
| `sales_pipeline/` (its own package) | Sales files → raw → silver → gold, a balance check, one pointer to the live version (ADR-0047). On dev since 28 Dec 2026, live on prod since 29 Dec 2026. With the warehouse on, as it is in both (ADR-0050), the site reads its published version from Aurora DSQL. |

### Properties and where each one is enforced

| Property | Enforced by | Proven by |
|---|---|---|
| Template as code | `specs/*.yaml`, Pydantic `extra="forbid"` | `tests/agents/report/test_spec.py` |
| SQL contract per section | `validate_sql` + `mode=ro` + `query_only` | `tests/agents/report/test_spec.py`, `tests/data/test_data.py` |
| No free-text numbers | `check.py`, one repair, `[unverified]` in `render.py` | `tests/core/test_check.py`, `tests/agents/report/test_graph.py`, `eval/report_eval.py` |
| Human publish gate | `gate_node` → `interrupt()` | `tests/agents/report/test_graph.py`, `tests/agents/report/test_cli.py` |
| Audit row | `audit.py`, written in `publish` and `reject` | `tests/agents/report/test_graph.py` |
| Version hash | `spec.spec_version` in state, footer and audit | `tests/agents/report/test_spec.py`, `tests/agents/report/test_graph.py` |
| Golden-report gate | `eval/report_eval.py` + `eval/datasets/golden/*.json` | CI job `eval` |
| Costed | `budget.py`, provider `cost_usd`, footer + audit | `tests/agents/report/test_graph.py::test_budget_stops_drafting_and_says_so` |
| Provider-agnostic | `core/providers/router.py` | `tests/core/test_router.py` |
| Private mode | `LLM_PROVIDER=ollama`, stdlib HTTP | `tests/agents/report/test_private_mode.py` |
| Crash-safe | one section per step, `durability="sync"`, `--resume` | `tests/agents/report/test_cli.py::test_crash_then_resume_completes_without_redrafting` |
| Schema linking without an LLM | `schema_graph.link` (lexical + shortest join path) | `tests/agents/sales_chat/test_schema_graph.py`, `eval/schema_linking_eval.py` (CI job `eval`) |
| Model sees only the linked subset | `LinkResult.subset()` → `sql_writer.user_message` | `tests/agents/sales_chat/test_schema_graph.py::test_prompt_carries_only_the_linked_subset` |
| Text-to-SQL cannot write or reach outside the link | `validate_sql` + `mode=ro` + `query_only` + `query.only_tables` authorizer | `tests/agents/sales_chat/test_schema_graph.py`, schema eval `control/unsafe` |

</details>
