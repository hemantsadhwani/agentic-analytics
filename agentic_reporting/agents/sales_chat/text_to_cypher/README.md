# Text to Cypher

**Cypher** is the query language of graph databases. Here a model writes one Cypher query for a question about
names, such as "which models are in Clothing?". Code refuses the query unless it passes six rules, and then runs it
read-only ([ADR-0030](../../../../docs/adr/0030-knowledge-graph-on-neptune-graph-sessions.md)).

## Start reading here
1. The text at the top of `__init__.py`: the six rules.
2. `running.py`: `ask`, the whole path.
3. `guard_rules.py`: `violations`, every rule a query breaks.

## The flow
1. `names.py` finds the names of the question in the value index.
2. `writer.py` asks the model for one query, with the graph's labels and those names.
3. `guard_rules.py`, `paths.py` and `names.py` check it. A broken rule gives the model one repair turn.
4. `running.py` limits the query to one loaded graph, and runs it with a time limit and a row cap.
5. A query that still breaks a rule is refused (`CypherRefused`).

## The files
| File | What it is |
|---|---|
| `running.py` | Runs a guarded query, and `ask`, the whole path |
| `writer.py` | The model call and its one repair turn |
| `guard_rules.py` | Rules 1 to 4: read-only, known labels and types, bounded paths |
| `paths.py` | Rule 5: every hop joins two classes that the schema joins |
| `names.py` | Rule 6: the query filters on the names of the question, and on no other |
| `patterns.py` | Reads a query without running it: its strings and its patterns |

`CypherAnswer` in `writer.py` has a comment and no docstring on purpose: a docstring would be sent to the model.
