"""ADR-0007 step 5 (ADR-0030): the knowledge graph in a graph database, queried with openCypher.

    python -m agentic_reporting.data.graphdb --db samples/adventureworks.sqlite          # load + check parity
    python -m agentic_reporting.data.graphdb --db samples/adventureworks.sqlite --check  # parity only

**Two servers, one dialect** (``GraphBackend``):

* **Amazon Neptune Analytics, as a graph session** (``NeptuneBackend``): the deployed store.
  ``NEPTUNE_GRAPH_ID`` names the graph; calls are signed with IAM (no password anywhere).
  The compute stops after a few idle minutes and the next query starts it again, so an idle
  graph costs only its storage. Read-only is the caller's IAM policy: the chat role holds
  ``NEPTUNE_READER_ACTIONS`` (ReadDataViaQuery, and StartGraph because a query wakes the
  compute) and nothing that writes.
* **Neo4j 5** (``Neo4jBackend``): the free test engine in CI (a service container). The
  connection comes only from ``NEO4J_URI``, ``NEO4J_USER``, ``NEO4J_PASSWORD``.

Every query here is written in the subset both run: no list properties (Neptune has none:
list values are one text, items joined by ``|``), static labels only, no constraint DDL
(Neptune's uniqueness is the node id ``~id``, set to ``<namespace>/<iri>``). Needs the optional
extra ``[graphdb]`` (neo4j driver, boto3, plus ``[ontology]``); tests skip without a server.

**One source of truth.** The property graph is converted from the RDF graph that
the ``ontology`` package builds (instances + SKOS vocabulary), and its labels and relationship types
come from the OWL TBox, which is generated from ``specs/entities.yaml``. Nothing here names a
business class or relation by hand:

* **nodes**: every IRI typed with an OWL class of the TBox. Labels = the class and its
  superclasses (``:Product:ProductTaxonomyLevel:BusinessEntity``), plus one *namespace* label
  (default ``:AgenticKG``) so a load owns exactly its nodes and never touches anything else in
  the database. Properties: ``iri`` (unique per namespace), ``name`` (the value, the chunk
  title, or the metric name), ``column``, ``matchKey`` (the value index's key),
  ``scheme``, ``topConcept``; chunks add ``source`` and ``contentHash``; metrics add their
  governed fields and ``synonyms`` (``"gross profit|profit"``: test one with
  ``any(s IN split(m.synonyms, '|') WHERE ...)``).
* **relationships**: every triple whose predicate is an OWL object property of the TBox, typed
  by the property's name in upper snake case (``ar:inProductSubcategory`` →
  ``:IN_PRODUCT_SUBCATEGORY``, ``ar:mentions`` → ``:MENTIONS``); and ``skos:narrower`` from an
  ambiguous metric word to the metrics it may mean (``:NARROWER``). ``skos:broader`` between
  values is not stored twice: every hierarchy property is a sub-property of it, so a roll-up
  walks the hierarchy types (``HIERARCHY``).
* ``skos:inScheme`` and ``skos:topConceptOf`` become the ``scheme`` and ``topConcept``
  properties; concept schemes are not nodes.

**Idempotent.** ``load`` removes labels a node should no longer carry, MERGEs every node on
its key and replaces its properties and labels, MERGEs every relationship, then deletes the
namespace's nodes and relationships that are not in the plan. Re-running gives the same
graph; ``diff`` compares the database with the plan node by node and edge by edge (not only
counts), so a corrupted edge is found.

The warehouse keeps the numbers; the graph keeps the map. No fact rows are loaded.
"""

from agentic_reporting.data.graphdb.backends import (
    NEPTUNE_READER_ACTIONS,
    GraphError,
    GraphStopped,
    NeptuneBackend,
    as_backend,
    connect,
    connect_backend,
    env_backend,
    env_config,
)
from agentic_reporting.data.graphdb.loading import diff, drop, load, read_graph
from agentic_reporting.data.graphdb.naming import DEFAULT_NS, ident, local, rel_type
from agentic_reporting.data.graphdb.plan import build_lpg
from agentic_reporting.data.graphdb.queries import Attribute, CypherKG
from agentic_reporting.data.graphdb.schema import GraphSchema, build_schema

__all__ = [
    "Attribute", "CypherKG", "DEFAULT_NS", "GraphError", "GraphSchema", "GraphStopped",
    "NEPTUNE_READER_ACTIONS", "NeptuneBackend", "as_backend", "build_lpg", "build_schema", "connect",
    "connect_backend", "diff", "drop", "env_backend", "env_config", "ident", "load", "local",
    "read_graph", "rel_type",
]
