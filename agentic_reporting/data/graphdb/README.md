# The graph database

The knowledge graph of `../ontology/`, loaded into a database that can walk it quickly. The deployed one is **Amazon
Neptune Analytics**; tests may use **Neo4j**. Both speak **openCypher**, a query language for graphs
([ADR-0030](../../../docs/adr/0030-knowledge-graph-on-neptune-graph-sessions.md)).

## Start reading here
1. `plan.py`: `build_lpg`, the nodes and relationships before anything is written.
2. `loading.py`: `load` and `diff`.
3. `backends.py`: the two servers behind one interface.

## The flow
1. `../ontology/` gives the graph as RDF.
2. `plan.py` turns it into nodes and relationships; `naming.py` makes their names safe.
3. `loading.py` writes the plan, and removes what the plan no longer holds.
4. `loading.py` reads the graph back and compares it with the plan, node by node.
5. `queries.py` asks it questions; `schema.py` tells the query writer which labels exist.

## The files
| File | What it is |
|---|---|
| `backends.py` | Neptune and Neo4j behind one interface, and their errors |
| `plan.py` | The RDF graph as nodes and relationships |
| `loading.py` | Write, read back, compare, drop |
| `schema.py` | The labels and relationship types, read from the ontology |
| `queries.py` | `CypherKG`: the same questions as `../ontology/queries.py`, in Cypher |
| `naming.py` | The label of one loaded graph, and safe names |
| `cli.py`, `__main__.py` | The command `python -m agentic_reporting.data.graphdb` |

Needs the optional extra `[graphdb]`. The tests that need a server are skipped without one.
