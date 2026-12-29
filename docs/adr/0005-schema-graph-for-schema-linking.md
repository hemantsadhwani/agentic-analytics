# 5. How does a question find the right tables?

**In one line:** Code finds the tables and the agreed metric first. The model only writes the query text.

## The problem
People will ask questions in plain English and expect a SQL answer.
Text-to-SQL rarely fails on grammar.
It fails on the wrong table, a join that is not allowed, or "revenue" meaning something new each time.
Giving the model the whole database makes all three worse.

## What we chose

```mermaid
flowchart LR
    A[Question in plain English] --> B["Map of tables, columns and joins"]
    B --> C[Code picks the tables and the agreed metric]
    C --> D{Confident enough?}
    D -- no --> E["Stop, no model call"]
    D -- yes --> F[Model writes SQL from that small piece]
    F --> G["Checked, then run read-only"]
```

- The map is built from the database's structure only. No data row is read.
- Agreed metrics, like net revenue, are defined once, in a reviewed file.
- Code matches the question's words to tables, columns and metrics. No model.
- A score below 0.5 stops the run before any model call.
- The SQL may read only the matched tables. Anything else fails to run.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Give the model the whole schema | More wrong tables; a big database does not fit in a prompt |
| Find tables with embeddings | Not needed for two small databases; word matching stays repeatable |
| Let the model define "revenue" each time | Same word, a different answer each time |

## What it cannot do yet
- A word nobody added to the map or the synonyms links nothing, or the wrong column.
- One main metric per question. "Revenue and MTTR" is not supported.
- The test uses hand-written SQL. A real model's SQL is not measured here.

## Try it
```
python -m agentic_reporting.agents.sales_chat.ask --db samples/sales.sqlite "Which region had the highest net revenue last month?"
python -m eval.schema_linking_eval --fake
```

## In short
> "I never hand the model the whole schema. Code links the question's words to tables and an
> agreed metric, using a graph built from metadata only. The model sees a few columns and
> writes only the SQL text. A database guard lets it read just the linked tables."

## New words
| Word | Meaning |
|---|---|
| SQL | The language for asking a database questions |
| text-to-SQL | A model turning a plain question into SQL |
| schema | The list of tables and columns in a database |
| join | Linking two tables by a shared key |
| metric | A business number with one agreed formula, like net revenue |
| synonym | Another word for a metric, such as "sales" for revenue |
| graph (map) | Boxes and links: here tables, columns, joins and metrics |
| metadata | Data about the data: names and keys, not rows |
| embeddings | Number lists that place similar texts close together |
| MTTR | Mean time to repair: average time to fix an incident |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**Status:** accepted · 2026-09-30

**Original title:** ADR-0005: A graph of the schema for schema linking; the LLM writes only the SQL text

### Context
Until now a human wrote every section's SQL. The next step is a question in plain English
("Which region had the highest net revenue last month?") answered with SQL. The usual
failures of text-to-SQL are not syntax. They are: the wrong table, a join the schema does
not support, and a business number computed a new way each time ("revenue" gross in one
answer, net in the next). Handing a model the whole schema makes all three more likely,
and on a real warehouse the whole schema does not fit in a prompt anyway.

### Decision
**The graph holds the map; the warehouse holds the rows.** `agentic_reporting/data/schema_graph.py`
builds a `networkx` graph from SQLite metadata only (`sqlite_master`, `PRAGMA table_info`,
`PRAGMA foreign_key_list`). No data row is read; `tests/agents/sales_chat/test_schema_graph.py` proves it with
an authorizer that denies every non-metadata read during the build.

* Nodes: tables, columns, join keys, governed metrics, metric synonyms.
* Edges: `has_column`, `joins_on`, `derives_from`, `synonym_of`.
* Join keys come from declared foreign keys, plus one inference rule: a shared `*_id`
  column that is the primary key of one side. The ops sample leaves `services.team_id`
  undeclared on purpose, so the rule is exercised.

**Governed metrics are the source of truth.** `specs/metrics.yaml` holds each metric's SQL
expression, grain, time column, synonyms and owner, reviewed in git like a report spec. A
metric is loaded into a database's graph only if its table and columns exist there.

**Linking is deterministic, with no LLM.** `link(question, graph)`:

1. Candidates by lexical overlap: a table, column, metric name or synonym links if all of
   its word stems appear in the question (lower-cased, plural `s` stripped, stop words out).
2. The highest-scoring metric wins and is expanded along `derives_from`
   (`mom_change_pct` brings in `net_revenue`).
3. Each candidate table is joined to the metric's table by the shortest path over
   `has_column`/`joins_on` edges. The union of those paths is the join path, so a table
   the question never names (`services`, between `incidents` and `teams`) is pulled in.
4. `confidence` = 0.4·[metric found] + 0.3·[every table joined] + 0.3·[share of content
   words explained]. It is a heuristic, not a probability. Below 0.5 the CLI stops before
   any model call.

**The LLM writes only the SQL text.** `sql_writer.write_sql` makes one structured call
(`{sql, uses_metrics, rationale}`) whose prompt holds only `LinkResult.subset()`: the linked
tables and columns, the join path and the metric definitions. The answer is refused unless
it passes the report-spec guard (`validate_sql`: one `SELECT`, no `;`, no comments, no write
keyword) and names only linked metrics. Execution goes through `query.run_query`: `mode=ro`,
`PRAGMA query_only`, the 200-row cap, and a new fourth lock, a SQLite authorizer that allows
reads of the linked tables only. A query that reaches outside the link fails to prepare.

**Evidence.** `eval/schema_linking_eval.py --fake` runs five golden questions per sample
database. It reports linking accuracy (tables and metric) and execution accuracy (rows
within 0.5% of a reference SQL that hard-codes the month). Two negative controls prove the
gates can fail: an `UPDATE`-writing provider (all refused, none executed) and SQL that
returns no rows (zero matches). It runs in CI.

### Consequences
* Linking is explainable and repeatable. Every linked node carries the word that linked it.
  The same question always gives the same subset, so a linking regression is a test failure.
* A metric's definition changes in one reviewed file, not in prompts.
* The model sees a few columns, not the schema: smaller prompts, fewer wrong tables.
* Lexical linking is brittle to vocabulary. A question that uses a word nobody put in the
  schema or the synonyms links nothing, or links the wrong column. The cure today is a
  synonym in `metrics.yaml`, reviewed like code.
* One primary metric per question. "Revenue and MTTR" is not supported.
* The `--fake` eval uses hand-written SQL. It proves linking, the guards, the read-only path
  and the comparison, not a model's SQL. A real-model schema eval is not built.

### Not built
* Embeddings for candidate retrieval (the lexical rule is enough for two small schemas and
  keeps the step deterministic and offline).
* Cross-database linking or federated joins: one graph per database.
* Learned or data-driven join inference (value overlap, query-log mining). Only declared
  foreign keys and the `*_id` name rule.
* Column-level read control (the authorizer is per table), and sample values in the graph.
* Text-to-SQL inside the report pipeline: specs are still written by a human.

</details>
