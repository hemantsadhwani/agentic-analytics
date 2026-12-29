# 16. Do we need a graph database server?

> **Revisited by [ADR-0030](0030-knowledge-graph-on-neptune-graph-sessions.md) (7 Dec 2026).** The two reasons below changed:
> Neptune graph sessions bill only storage when idle, and the chat now gets questions about how
> names relate, which have no sum. The knowledge graph now runs in Neptune; sums stay in SQL.

**In one line:** Not now. Our questions are sums, and SQL already answers sums.

## The problem
Many teams add a graph database server next to their business word map.
Such a server runs all the time and is billed even when idle.
We must decide if our questions need one, and what would change our mind.

## What we chose

```mermaid
flowchart LR
    A[A new kind of question] --> B{A sum over sales rows?}
    B -- yes --> C[SQL in the database]
    B -- paths --> D["Measure first: path questions, SQL time, server cost"]
    D --> E{SQL too slow or too hard?}
    E -- yes --> F[Then add a graph server]
    E -- no --> C
```

- The test question, profit of one product line this quarter and last year, is a sum. That is SQL's job.
- The levels we need, like product to category, are already keys in the database.
- A graph server is billed every hour, even idle. Our whole cloud budget is $100.
- Every service is one more thing to run, secure and explain.
- The earlier Neo4j work stays in the repo as an example, off the product path.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Run Neo4j or Amazon Neptune now | Numbers stored twice, billed hourly, answers no product question |
| Delete the Neo4j work | It is a worked example; its tests still run |

## What it cannot do yet
- Path questions, like "everything downstream of this part", are not answered.
- Links cannot be queried as they were on a past date.

## Try it
```
python -m agentic_reporting.agents.sales_chat.chat --db samples/adventureworks.sqlite "What was the profit on Mountain Bikes this quarter vs last year?"
pytest -q tests/agents/sales_chat/test_schema_graph.py
```

## In short
> "My test question, profit of one product line this quarter and last year, is a sum over
> sales rows. SQL answers it in one query. A graph server would store the numbers twice and
> bill every hour, against a $100 budget. I would add one only for path questions, after
> measuring the SQL answer first."

## New words
| Word | Meaning |
|---|---|
| graph database server | A separate database of boxes and links, for path questions |
| Neo4j, Neptune | Two graph database servers; Neptune runs on AWS |
| path question | "How is A connected to B?", through any number of links |
| sum question | Adding up rows that match a filter |
| SQL | The language for asking a database questions |
| repo | The project's code folder, kept in git |
| schema graph | Our in-memory map of tables and joins, built at start |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**Status:** accepted · 2026-12-05

**Original title:** ADR-0016: No graph database server on the product path, and what would change that

### Context
"The ontology is the spine": one written definition of each metric, entity, hierarchy and
time rule, used by the chatbot, the reports and the forecasting (ADR-0014, `docs/spine.md`).
A common next step in that story is a graph database server (Neo4j, or Amazon Neptune on
AWS). This ADR records why the product does not run one now, and the test for when it should.

Words used below:

* **Graph database server:** a separate database that stores nodes and edges and answers
  path questions in a graph query language (Cypher for Neo4j). It runs as its own service.
* **Schema graph:** this repo's map of the warehouse (tables, columns, joins, metrics). It is
  a `networkx` graph held in memory, built from the database's own metadata when the app
  starts (`agentic_reporting/data/schema_graph.py`). It is not a server and holds no data rows.
* **Scale to zero:** a service that costs nothing while nobody uses it.

### Decision
**No graph database server on the product path.**

1. **The test question is a sum.** "Profit of one product line this quarter and last year"
   is a sum over sales rows, filtered by a product and two date ranges. That is SQL's job,
   and the warehouse already does it in one query. A graph server would hold the same
   numbers a second time, and the second copy can drift from the first.
2. **The hierarchy the questions need is already in the warehouse.** Product → subcategory →
   category and region → country → group are foreign keys and columns. The schema graph
   finds the join path; the value index turns a name into an exact filter. Neither needs a
   server.
3. **Cost.** A graph server is billed for every hour it runs, even with no questions. It does
   not scale to zero. The product runs on a small cloud budget. The rest of the product is
   serverless (a function per request, a database file read-only).
4. **One more thing to run.** Someone must explain, run and secure every service in the
   product. A server that answers no product question is cost without a reason.

**What exists, and is not on the product path.** `agentic_reporting/data/graphdb.py` and
`agentic_reporting/agents/sales_chat/text_to_cypher.py` are an earlier exploration (ADR-0007, step 5): the same
graph loaded into a local Neo4j, Cypher roll-ups that equal SQL, and a guarded text-to-Cypher
path with its own golden questions. Their tests run only when a Neo4j server is configured.
The chatbot, the reports and the forecasting do not call them.

### When to add one
Add a graph database when the questions are about **paths**, not sums:

* "How is supplier A connected to customer B?" (through which parts, plants, shipments);
* many hops of unknown length ("everything downstream of this part");
* relationships that change often and must be queried as they were on a date;
* a relationship count that grows faster than the rows a SQL join can walk in time.

None of these is a question this product answers today. If one becomes one, the first step
is a measured case: a golden set of path questions, the SQL answer (recursive CTE) and its
time, and a cost estimate for a server that cannot scale to zero. Only then a server.

### Consequences
* The spine stays files in git (`specs/metrics.yaml`, `specs/entities.yaml`, the time rules in
  `agentic_reporting/agents/sales_chat/timeframe.py`) plus a view in the warehouse. A change to a definition is
  a reviewed diff.
* The schema graph is rebuilt from the database at start. It costs nothing when idle.
* The Neo4j exploration stays in the repo as a worked example. Its CI job and tests are
  unchanged; it is not part of what is deployed.

</details>
