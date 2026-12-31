# 30. Where does the knowledge graph run? Amazon Neptune, as a graph session

**In one line:** The chat answers "which ... are in ..." questions from the knowledge graph in Amazon Neptune, whose compute stops when idle, so an unused graph costs only its storage.

## The problem
Some questions name no number: "Which resellers in Ontario are a Value Added Reseller?",
"Which provinces roll up to Europe?". The SQL route has no metric to sum, and documents do not
list every reseller. The knowledge graph holds exactly these links. ADR-0016 kept it off the
product because a graph server bills every hour, even idle. Neptune graph sessions remove that
cost, and the product now gets these questions.

## What we chose

```mermaid
flowchart LR
    A[Question names no metric] --> B{Asks how names relate? code rule}
    B -- yes --> C[Model writes one Cypher query]
    C --> D[Guard: read-only, known labels, resolved names]
    D --> E[Neptune graph session, read-only role]
    E --> F[Answer = template over the rows]
    B -- no --> G[Documents]
    D -- refused twice --> G
```

- **One graph database, Neptune.** The graph's types come from `specs/entities.yaml` (the same source as the ontology) and its nodes and links from the warehouse's master data; it is loaded on every deploy, then checked node by node and edge by edge.
- **A graph session, not a provisioned graph.** Its compute stops after a few idle minutes; the next query starts it in seconds. Idle cost: storage, about $0.26 a month.
- **Read-only by IAM.** The chat role may run read queries and start the compute. Neptune itself refuses a write from it, even one that got past the guard.
- **Two models, one fallback.** Gemma 3 12B writes the Cypher; if the guard refuses it, DeepSeek V3.2 gets the question once. 24 of 24 golden questions right on Neptune, $0.0005 a question.
- **The answer text is a template.** No model writes it, so it cannot misstate a name or a count.
- **Neo4j stays only in CI**, as a free test engine. The same Cypher runs on both.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Neptune Database Serverless | Minimum 1 capacity unit, always on: about $135 a month idle |
| Neptune Analytics, provisioned | About $400 a month running; still $40 paused |
| Neo4j on a server | Another server to run, patch and pay for every hour |
| SQL for these questions | Every roll-up is a hand-written join; the graph already holds the paths |
| SPARQL in the cloud | Neptune Analytics speaks openCypher only. SPARQL and SHACL still run where they belong: at build time, on the generated ontology |

## What it cannot do yet
- Terraform cannot create a graph session yet. `infra/neptune_graph.py` makes it by name and Terraform gets its id.
- The first question after an idle spell waits while the graph starts (measured 6 to 13 s). The answer says so.
- Neptune does not check tags on queries, so the query grant names every graph in this account, not only this product's.

## Try it
```
NEPTUNE_GRAPH_ID=g-... AWS_PROFILE=agentic python -m agentic_reporting.data.graphdb --db samples/adventureworks.sqlite
NEPTUNE_GRAPH_ID=g-... AWS_PROFILE=agentic pytest -q tests/data/test_graphdb.py tests/agents/sales_chat/test_graph_chat.py
```

## In short
> "Questions about how names relate go to a knowledge graph in Amazon Neptune. It runs as a graph session, so it costs nothing but storage when nobody asks. The model writes one Cypher query, code checks it, and the role can only read. Neptune refuses a write even if one slipped through."

## New words
| Word | Meaning |
|---|---|
| Graph session | A Neptune Analytics graph whose compute stops when idle and starts on the next query |
| openCypher | The query language for property graphs, used by Neptune and Neo4j |
| s-NCU | Session capacity unit: 1 GiB of memory. Billed per hour only while running |
| Fallback model | A second model asked only when the first one's answer is refused |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**Measured 7 Dec 2026, ap-south-1.** Load of AdventureWorks: 1,623 nodes, 3,101 relationships,
5.4 s warm, 12.7 s from idle; parity exact. Cold first query on a fresh session: 5.9 s.
`tests/data/test_graphdb.py` + `tests/agents/sales_chat/test_graph_chat.py` on Neptune: 138 passed, 4 skipped (the
small fixture skips four AdventureWorks-only checks); the read-only check ran with a federation token. Cypher benchmark
on Neptune (`eval/results/cypher_bench_neptune_gemma-3-12b_2026-12-07.json`): 24/24, dev 16/16
(12 without the fallback), held-out 8/8 (7 without), $0.012404 in all; controls: 23/23 writes
refused, 22/23 dropped names refused, 0 wrong answers scored right.

**Prices (AWS price list, ap-south-1, 7 Dec 2026).** Graph session $0.071 per s-NCU-hour while
running (minimum 4 s-NCU = $0.284 an hour); storage $0.258 per GB-month. Neptune Database
Serverless $0.1848 per NCU-hour, minimum 1 NCU. Neptune Analytics 16 m-NCU $0.552 an hour,
paused 10%.

**Neptune's openCypher, as found.** No list properties (lists are stored as one text, `a|b`,
read with `split()`); no `SET n:$(...)` dynamic labels (static labels per group); no constraint
or index DDL (uniqueness = the node id `~id` = `<namespace>/<iri>`); two property matches in one
`MATCH` build every pair of nodes (out of memory on 1,600 nodes), so nodes are found by `~id`;
some queries just after a start answer "please resubmit the query" (retried, 4 tries, backoff);
a runaway query is stopped for time or for memory (`GraphStopped`).

**Update, 31 Dec 2026: "502: Bad Gateway".** One dev deploy failed in its load step: Neptune
answered the first query with 502, three times within seconds (the AWS library's own tries), and
answered normally a few minutes later. The graph was `AVAILABLE` all the time. A caller may now
ask the client to be patient (`NeptuneBackend(..., patient=True)`): after a 502 it waits 5, 10,
20, 30 and 30 seconds (95 in all), writes one `graph_wait` log line for each wait, and then gives
up with the same error. Only the load command asks for it; each of its writes may be repeated
(MERGE, SET, REMOVE, a DELETE by condition). The chat and the tower's warm-up stay impatient:
a person is waiting there, and each has its own fallback. Only 502 is waited through: a 504 can
mean a query that is still running. Tests: `tests/data/test_graph_retries.py` (offline, a fake
client); the wait has not been seen on a real 502 yet.

**IAM.** A query on a graph session needs `neptune-graph:StartGraph` as well as
`ReadDataViaQuery`: the query wakes the compute. Chat role: those two, on its one graph
(`infra/modules/app/graph.tf`; pinned by `tests/deploy.tftest.hcl`). Deploy role: create only
with `aws:RequestTag/project = agentic-ref`; get, update, delete only on resources with that
tag; queries on `graph/*` in the account (Neptune evaluates no tag on queries). Proved with a
federation token holding exactly those statements: create, load, parity all passed; an
untagged graph was refused.

**Routing rule** (`graph_chat.is_graph_question`): starts with which / what / how many / list /
name / show; names a kind of thing from the entity labels (last word and last two words,
singular and plural); has a relation word (in, under, roll up to, belong to, located in, part
of, of business type, come in, has, have). All 23 golden graph read questions match, none of the
19 golden document questions.

**Files.** `agentic_reporting/data/graphdb/` (`NeptuneBackend`, `Neo4jBackend`),
`agentic_reporting/agents/sales_chat/text_to_cypher/`, `agentic_reporting/agents/sales_chat/graph_chat.py`, `infra/neptune_graph.py`,
`infra/modules/app/graph.tf`, `tests/agents/sales_chat/test_graph_chat.py`, `.github/workflows/deploy.yml` (ensure,
load, parity, live graph tests), `promote.yml` (ensure, load, parity). Revisits ADR-0016.
</details>
