"""The ontology layer (ADR-0007): the knowledge graph in W3C standards, generated from the specs.

    python -m agentic_reporting.data.ontology                     # regenerate ontology/*.ttl from specs/
    python -m agentic_reporting.data.ontology --check             # fail if ontology/*.ttl is stale
    python -m agentic_reporting.data.ontology --db samples/adventureworks.sqlite   # + instances, SHACL

Needs the optional extra: ``pip install -e ".[ontology]"`` (rdflib, pyshacl). The SQL route never
imports it; the graph route does (``graphdb.py``, ``graph_chat.py``) when ``NEPTUNE_GRAPH_ID`` is set.

**One source of truth.** Every triple comes from ``specs/entities.yaml``, ``specs/metrics.yaml``,
``specs/documents.yaml`` or the warehouse's master data. Nothing is written twice by hand: the
committed ``ontology/*.ttl`` files are generated, and a test fails when they drift from the specs.

* ``ontology/agentic-analytics.ttl`` (OWL): the entity classes and their subclass tree, an object
  property per declared hierarchy level (``ar:inProductSubcategory``, a sub-property of
  ``skos:broader``) and per declared relation (``ar:hasColour``, ``ar:locatedIn``), and the
  datatype properties of metrics, entities and document chunks.
* ``ontology/vocabulary.ttl`` (SKOS): the concept schemes, every governed metric as a
  ``skos:Concept`` (label, synonyms as ``skos:altLabel``, definition, owner, expression), and each
  ambiguous word ("sales") as a broader concept whose ``skos:narrower`` are the metrics it may mean.
* ``ontology/shapes.ttl`` (SHACL): what a valid graph looks like. Generated from the entity spec
  (one parent per value, the parent of the right class, functional relations) plus fixed rules
  (one label per concept, labels unique per class, no hierarchy cycles, every chunk's entity
  tags resolve to a typed node).
* the instance graph (ABox), built from one database and not committed: every value the value
  index reads (``values.py``) becomes a concept of its class, with ``skos:prefLabel`` (the exact
  value), ``skos:hiddenLabel`` (the value index's match key) and ``ar:column``; the declared
  hierarchy and relations come from the warehouse (a foreign key, reused from the value index,
  or the same row); every document chunk with the entities it mentions.

The warehouse keeps the numbers; the graph keeps the map. No fact rows are loaded.
"""


try:
    import rdflib  # noqa: F401 - imported here only to name the missing extra
except ImportError as exc:   # pragma: no cover - exercised only without the extra
    raise ImportError('the ontology layer needs the optional extra: pip install -e ".[ontology]"') from exc

from agentic_reporting.data.ontology.cli import main
from agentic_reporting.data.ontology.entity_spec import load_spec
from agentic_reporting.data.ontology.files import DEFAULT_OUT, FILES, read_ttl, stale, write_ttl
from agentic_reporting.data.ontology.instances import build_instances, full_graph
from agentic_reporting.data.ontology.queries import (
    ambiguous_names,
    chunks_about,
    count_by_parent,
    members,
    related_under,
    resolve_metric,
    resolve_name,
)
from agentic_reporting.data.ontology.shapes import build_shapes
from agentic_reporting.data.ontology.tbox import build_tbox
from agentic_reporting.data.ontology.terms import (
    AR,
    ARS,
    ID,
    METRIC_FIELDS,
    chunk_iri,
    entity_iri,
    group_iri,
    metric_iri,
)
from agentic_reporting.data.ontology.validation import validate
from agentic_reporting.data.ontology.vocabulary import build_vocabulary

__all__ = [
    "AR", "ARS", "DEFAULT_OUT", "FILES", "ID", "METRIC_FIELDS", "ambiguous_names", "build_instances",
    "build_shapes", "build_tbox", "build_vocabulary", "chunk_iri", "chunks_about", "count_by_parent",
    "entity_iri", "full_graph", "group_iri", "load_spec", "main", "members", "metric_iri", "read_ttl",
    "related_under", "resolve_metric", "resolve_name", "stale", "validate", "write_ttl",
]
