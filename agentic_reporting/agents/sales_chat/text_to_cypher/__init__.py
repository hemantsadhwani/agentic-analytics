"""Question → Cypher → rows, governed: the LLM writes the query text and nothing else.

    schema = build_schema()                                     # labels + types, from the TBox
    names = resolve(question, idx, spec)                        # values found in code, no LLM
    w = write_cypher(question, names, schema, provider)         # ONE structured call (+1 repair)
    result = run_read(backend, w.cypher, schema)                # read-only, timeout, row cap

The model sees the graph schema (generated from the ontology) and the names the value index
resolved in the question. Its Cypher is refused (``CypherRefused``) before it reaches the
database unless ``guard`` passes:

1. one read-only statement: it starts with MATCH, OPTIONAL MATCH, WITH, UNWIND or RETURN and
   has a RETURN; no ``;``, no comments, no ``$`` parameters, no backtick-quoted names;
2. no write or admin clause: CREATE, MERGE, DELETE, DETACH, SET, REMOVE, DROP, LOAD CSV,
   FOREACH, CALL (procedures and subqueries alike), USE, SHOW, GRANT, ... and no procedure or
   function namespace ``apoc.``, ``dbms.``, ``db.``, ``gds.``;
3. every label in a node pattern and every type in a relationship pattern is in the schema;
   node label expressions are plain (``:A:B``, no ``|``, ``&``, ``!``, ``%``);
4. every variable-length path has an upper bound of at most ``MAX_HOPS``; no unbounded
   quantified path pattern;
5. every hop joins classes the schema joins: ``(:Reseller)-[:LOCATED_IN]->(:SalesTerritoryCountry)``
   is refused (LOCATED_IN goes to a StateProvince); a variable-length hop must be able to reach
   its end class over the listed types within its bounds (``path_violations``);
6. every value the question named (resolved in code) appears in it as a string literal, every
   name it filters on (``{name: '...'}``, ``x.name = '...'``) is one of those values, on a node
   of the class it was resolved to (``name_violations``). A miss gets one repair round-trip
   that names it, then the question is refused. This is the dropped-filter check of
   ``sql_writer.py``, for Cypher, plus a check that no filter value is invented.

``run_read`` then adds the namespace label to every labelled node pattern (the query sees one
loaded graph only), and runs it read-only with a server-side timeout and a row cap. The server
enforces read-only as well as the guard: on Neptune (deployed) the caller's IAM policy allows
``neptune-graph:ReadDataViaQuery`` (and StartGraph, to wake the compute) and nothing that
writes; on Neo4j (CI) the query runs in a read transaction
(``Neo.ClientError.Statement.AccessMode`` on a write).
"""

from agentic_reporting.agents.sales_chat.text_to_cypher.guard_rules import CypherRefused, guard, violations
from agentic_reporting.agents.sales_chat.text_to_cypher.names import missing_names, name_violations
from agentic_reporting.agents.sales_chat.text_to_cypher.running import GraphTarget, ask, run_read, scope
from agentic_reporting.agents.sales_chat.text_to_cypher.writer import EXAMPLES, CypherAnswer, write_cypher

__all__ = [
    "CypherAnswer", "CypherRefused", "EXAMPLES", "GraphTarget", "ask", "guard", "missing_names",
    "name_violations", "run_read", "scope", "violations", "write_cypher",
]
