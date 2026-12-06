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

### Properties and where each one is enforced

| Property | Enforced by | Proven by |
|---|---|---|
| Template as code | `specs/*.yaml`, Pydantic `extra="forbid"` | `tests/test_spec.py` |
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
