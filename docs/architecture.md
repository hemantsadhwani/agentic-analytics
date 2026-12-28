# Architecture: how do the parts fit together?

**In one line:** Reports and the chatbot share one database; code checks the model on both.

## The idea
There are two paths over one read-only database.
A report runs fixed steps and pauses for an approver.
The chatbot links a question to tables and metrics in code.
Then a model writes one query, and code guards it.
The tables in "More detail" show where each rule is enforced.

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
```

## How it works here
- `spec.py` and `skills.py` load a report; only one read-only SELECT per section.
- `data.py` runs SQL read-only and caps results at 200 rows.
- `graph.py` wires the steps: queries, forecast fetch, drafts, checks, the approver's pause.
- `check.py` checks every number, with no model.
- `providers/` holds the model choices: fake, anthropic, bedrock, bedrock-converse, ollama.
- `schema_graph.py` and `sql_writer.py` turn a question into guarded SQL.
- `investigate/` answers "why did it change?" with code first, four agents, and a planner when no part stands out (see "More detail").
- `demand_agent/` is a second agent, deployed on its own. The sales assistant asks it for a forecast review over A2A (see "More detail").

## Try it

```
python -m agentic_reporting.ask --db samples/sales.sqlite "Which region had the highest net revenue last month?"
pytest -q tests/test_spec.py tests/test_graph.py tests/test_schema_graph.py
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

> Updated 5 Dec 2026: the summary above reflects the current code; the text below is the original record.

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

 Provider (providers/): fake | anthropic | bedrock | ollama     Budget: --max-usd, --max-llm-calls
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
                               execute(): data.run_query
                                 mode=ro + query_only + 200-row cap
                                 + SQLite authorizer: reads of linked tables only
                                     │
                                     ▼
                               rows (printed by `python -m agentic_reporting.ask`)
```

### "Why did it change?": the investigation route (ADR-0035)

The chat has one more route, `investigate`. It starts only when two things hold: the switch
`INVESTIGATE_ENABLED=1` is set, and the request came through one of the two AG-UI routes
(`/api/agui`, `/api/me/agui`). Only those routes set the internal flag (`service.py`); the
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

In LangGraph terms (`investigate/graph.py`): `plan → work (one Send per task) → check →
follow_up → work2 (one Send per task) → check2 → write → record`. A round with no tasks skips
straight on. The tasks of one round run in parallel, up to 6 at once.

**What is code and what is a model decision.**

| Step | Code | Model |
|---|---|---|
| Gate (`gate.py`) | all of it: why-word, one governed metric, two periods; refuse a target question; ask about a tie | none |
| Measure (`investigator.prepare`, `completeness.py`, `cuts.py`) | both totals, the change, each period's completeness, a like-for-like figure when a source is missing | none |
| Code first (`code_first.py`) | measures every split; keeps the standard ones and those where a part stands out; plans round 2 itself when one does | none |
| Plan, in mode `always` only (`planner.py`) | adds its own sales task with the standard splits to every plan (round 1's minimum, no model call); validates the plan, one repair, then the standard plan; copies the scope into every task | which agents to ask, and a plain ask for each (at most 5 tasks beside code's own) |
| Sales analyst (`agents.py`, `cuts.py`) | runs the standard splits; checks the picks; skips a repeat; compiles and runs the SQL for each period; every share | which further cuts and drill-downs, from a typed list |
| Forecast check | an MCP tool call; inside or outside the band | none |
| Documents | finds the promotions and data notes that match the dates and channel | which passages to cite (the documents route, on the chat model) |
| Relationships | the graph route's guard; a template answer | the Cypher query (the graph route) |
| Checker (`checker.py`) | every finding against its own rows; one retry for a failed pick | none |
| Second round, when no part stands out (`planner.follow_up`) | turns the pick into a task; adds the playbook's minimum tasks | which mover to look at next |
| Writer (`writer.py`) | the lines, the headline, the data-gap lines, the forecast verdict when it can be compared; checks the summary's numbers, cause words and names | a summary of at most 3 sentences, from the lines only |

The planner, the cut picks, the second round and the summary use `PLANNER_MODEL`
(default `deepseek.v3.2`) when the product runs on Bedrock Converse (`investigator.planner_provider`).

**Where the caps live.** In the playbook, `skills/investigate-a-change/rules.yaml` (`caps:`).
`investigate/limits.py` reads them and applies any environment override, and one `Meter` counts
model calls, tokens and cost across every thread of a run. It refuses a model call once the
calls, the dollars or the time are used up. A task that is late or refused is marked as not
finished, and the answer is `partial`.

**Why no checkpointer here.** A report run keeps LangGraph checkpoints because it pauses at the
gate and waits for an approver. An investigation does not: it lasts seconds,
inside one request, and never waits for a person. So it has no checkpointer
(`graph.build(checkpointer=None)`). Its durable trace is the run record: one item per run in the
state store (owner `org` on the public page, `u:<id>` when signed in; kind `investigation`;
kept 90 days; `investigate/record.py`).

### Long investigations: the same team as a job (ADR-0049, off by default, not deployed)

The quick route above lives in one request. A long one is a job on AWS Step Functions, and each
step is one short call of the function `aref-<env>-long`:

```
page -- /api/me/long* --> chat service -- StartExecution / SendTaskSuccess --> state machine
                               |                                                   | one step per call
                               v                                                   v
                         state table  <-- each step's result, once --  aref-<env>-long --> models
                               |                                                   |
                          past cases  <-------- after an approval -----------------+
```

The steps reuse the parts of the quick route: `prepare`, `code_first`, the planner, the agents, the
checker and the writer. What is new is around them, in `agentic_reporting/long_investigation/`:

- `steps.py` asks at every step: is the job wanted, may this person read the data, is it the same data?
  Once the answer is written it stands: new data or a pause takes no approval away.
- `here.py` lets the API do a job's last steps when Step Functions cannot be woken.
- `ledger.py` keeps each step's result once, and counts its dollars once.
- `rounds.py` and `judge.py` hold the stop rule. No model decides when to stop.
- `desk.py` is everything the API may do, with the owner from the token.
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
  demand_review/client.py  ───────────────────────►     door.py: two tokens, 401/403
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
| Run again (`taskstore.py`) | A finished review frees its month. A waiting one is replaced by the new one in one transaction. A running one is never replaced | none |

**Why the task is stored and dispatched.** A Lambda function freezes when it has answered. Work
left running in it would die. So the front door writes the task and hands it to a second
function; the caller reads the task again until it changes.

**Why the caller is plain HTTP.** Four calls do not justify the SDK and its dependencies in the
sales assistant. The protocol is the contract: `demand_review/contract.py` is the caller's own
copy of the typed parts, and a test proves it equals the agent's.

**The boundary in code.** Nothing under `agentic_reporting/` imports `demand_agent`, and
`demand_agent` imports only `tokens`, `identity` and `providers` from it
(`tests/test_demand_boundary.py`). Nothing the agent says enters a prompt on the sales side.

### Learning new names (ADR-0046; a person says yes to every word; off)

The older design had no person in it, and both its proofs failed: in the second one 5 of 10 true words were
learned and 2 false ones went live. Now no word reaches anybody before a named person said yes to it. Its
proof on the real models failed as well: no false word went live, but 15 of 30 true words were learned and 24
were needed. An AI played the approver there. A fourth run, after three repairs, ended at its spending cap
without a result and could not have passed. So it stays off.

People ask with their own words. When a signed-in person asks again in known words, the app saves the
one word it did not understand, what it meant, the country, the day and a scrambled person code. A word
nobody explains is not saved. Once a month a job turns words that enough different people explained in
the same way into names, and a person says yes or no to each.

```
a question  ->  learning/learner.py   saves the word and what it meant (state table, 90 days)
                                              |
Step Functions, monthly (learning.tf):  group -> propose -> route -> test -> release
                                              |                         |
                     owner/<word>.yaml  <- a doubt              |       |
                                                                |       versions/<n>.json + live.json
            waiting.json  <- a tested word without a yes  ------+       |      (only names with a yes)
                 |                                                      |
            a person: learning waiting | yes | no  ->  yeses.json  -> the next run
                                                                        |
the next question  <-  learning/reading.py   puts the known words in, below the vocabulary and
                                             below the person's own saved words
```

| Step (`learning/`) | What it does | Model |
|---|---|---|
| Group (`grouping.py`, `rollout.py`) | Counts different people for each word and country; spellings with the same letters are counted together; moves live words wider or takes them back | none |
| Propose (`proposer.py`) | One typed draft for each word; it may only point to a thing that exists | DeepSeek V3.2 |
| Route (`routing.py`) | Safe, the owner's, never, or wait | none |
| Test (`regression.py`, `paid.py`) | Every open golden question must read as before; then questions with each new word must bring the rows of the known words | the chat model |
| Release (`library.py`) | A tested word without a yes waits. The names with a yes become a new version that never changes, and one move of the pointer | none |
| A person (`asking.py`, `__main__.py`) | Reads one paper for each word, made by code, and says yes or no by name | none |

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
| `ingest/door.py` | Waits for two facts: who signed the upload (Amazon S3's own event) and GuardDuty's verdict | none |
| `doc_screen.py`, `doc_question.py` | One question to DeepSeek V3.2. A long text is judged in overlapping parts. After a first "hold", two of three answers decide. No reply, or the day's dollars spent, means the file fails and the last version stays | one per text, one per pair of neighbours, up to two more after a hold |
| `ingest/hidden.py` | Finds words that the page does not show, on a drawing of the page, and invisible characters | none |
| `ingest/clash.py` | Compares stated prices and sales with our data, read where the site reads it: the file or the warehouse | none |
| `ingest/decisions.py` | Release or reject a text named by its hash | a release reads the text with its neighbours |
| `ingest/removal.py`, `blocked.py` | Take a file out by its hash, block the texts a person names, unblock one | none, but the version that comes back is screened again |
| `ingest/versions.py` | Put an earlier version back; keep the history of decisions | a put-back is screened again |

### Modules

| Module | Role |
|---|---|
| `spec.py` | YAML spec → Pydantic model; refuses anything but one read-only SELECT; `spec_version` = sha256 of the file bytes. |
| `data.py` | Runs a section's SQL read-only, caps rows at 200, flattens numeric cells into facts, collects years from date cells; optional table allow-list (SQLite authorizer). |
| `draft.py` | One structured provider call per section; the prompt carries only that section's rows and facts. |
| `check.py` | Deterministic number checker and `redact`. |
| `graph.py` | The LangGraph `StateGraph`: nodes, routing, `interrupt()` gate, publish, audit writes. |
| `render.py` | Markdown report: sections, `[unverified]` marks, Sources table, provenance footer. |
| `audit.py` | The audit log on the state store (owner `org`, kind `audit`, key = thread; ADR-0024). |
| `approval.py` | `decide()`: the one door to the gate; approver role and the four-eyes rule. |
| `run.py` | CLI: run, pause, resume, continue after a crash, list. |
| `providers/` | `Provider` protocol, Anthropic, Bedrock, Ollama, `FactsFakeProvider`, `FabricatingProvider`, scripted `FakeProvider`. |
| `budget.py` / `checkpoint.py` | Spend ceiling over the JSON state; the checkpointer (SQLite, or DynamoDB via `langgraph-checkpoint-aws`). |
| `schema_graph.py` | Schema graph from SQLite metadata + `specs/metrics.yaml`; deterministic `link()`; JSON dump. |
| `sql_writer.py` | `write_sql` (one structured call over the linked subset, guarded) and `execute` (read-only, linked tables only). |
| `ask.py` | CLI: question → linked subset → SQL → rows. |
| `sales_pipeline/` (its own package) | Sales files → raw → silver → gold, a balance check, one pointer to the live version (ADR-0047). On dev since 28 Dec 2026, off on prod. With the warehouse on (ADR-0050) the site reads its published version from Aurora DSQL. |

### Properties and where each one is enforced

| Property | Enforced by | Proven by |
|---|---|---|
| Template as code | `specs/*.yaml`, Pydantic `extra="forbid"` | `tests/test_spec.py` |
| Learned names cannot change a known word | `learning/reading.py` (`_replaceable`), `learning/routing.py` | `tests/test_learning_in_use.py`, `tests/test_learning_routing.py` |
| One learned word never decides about another, and a person's no is kept | `learning/grouping.py`, `learning/desk.py`, `learning/library.py` (`Blocks`) | `tests/test_learning_safeguards.py` |
| No learned word is live without a named person's yes to exactly that word, place and meaning | `learning/library.py` (`_move`, the one function that moves the pointer), `learning/approvals.py`; `learning.tf` denies the job the file with the yeses | `tests/test_learning_approvals.py`, `infra/modules/app/tests/learning.tftest.hcl` |
| A learning run releases once, whatever stops it | `learning/library.py`, one file per step | `tests/test_learning_steps.py` |
| SQL contract per section | `validate_sql` + `mode=ro` + `query_only` | `tests/test_spec.py`, `tests/test_data.py` |
| No free-text numbers | `check.py`, one repair, `[unverified]` in `render.py` | `tests/test_check.py`, `tests/test_graph.py`, `eval/report_eval.py` |
| Human publish gate | `gate_node` → `interrupt()` | `tests/test_graph.py`, `tests/test_cli.py` |
| Audit row | `audit.py`, written in `publish` and `reject` | `tests/test_graph.py` |
| Version hash | `spec.spec_version` in state, footer and audit | `tests/test_spec.py`, `tests/test_graph.py` |
| Golden-report gate | `eval/report_eval.py` + `eval/datasets/golden/*.json` | CI job `eval` |
| Costed | `budget.py`, provider `cost_usd`, footer + audit | `tests/test_graph.py::test_budget_stops_drafting_and_says_so` |
| Provider-agnostic | `providers/router.py` | `tests/test_router.py` |
| Private mode | `LLM_PROVIDER=ollama`, stdlib HTTP | `tests/test_private_mode.py` |
| Crash-safe | one section per step, `durability="sync"`, `--resume` | `tests/test_cli.py::test_crash_then_resume_completes_without_redrafting` |
| Schema linking without an LLM | `schema_graph.link` (lexical + shortest join path) | `tests/test_schema_graph.py`, `eval/schema_linking_eval.py` (CI job `eval`) |
| Model sees only the linked subset | `LinkResult.subset()` → `sql_writer.user_message` | `tests/test_schema_graph.py::test_prompt_carries_only_the_linked_subset` |
| Text-to-SQL cannot write or reach outside the link | `validate_sql` + `mode=ro` + `query_only` + `data.only_tables` authorizer | `tests/test_schema_graph.py`, schema eval `control/unsafe` |

</details>
