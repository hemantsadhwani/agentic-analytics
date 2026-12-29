"""ADR-0007 step 5 (ADR-0030): the knowledge graph in a graph database, Cypher checked against SQL
and against the RDF graph. The same tests run on either server:

* **Neptune Analytics** (the deployed store) when ``NEPTUNE_GRAPH_ID`` is set, with AWS
  credentials allowed to query it (the deploy workflow runs them against the live graph);
* **Neo4j 5** when ``NEO4J_URI``, ``NEO4J_USER`` and ``NEO4J_PASSWORD`` are set (CI job
  ``graphdb`` starts ``neo4j:5`` as a service container).

Needs the optional extra ``pip install -e ".[graphdb]"`` (rdflib + pyshacl, and the neo4j
driver or boto3); tests that need a server skip without one. Every load goes into a test
namespace label (``TestKG...``), dropped at the end, so the ``:AgenticKG`` graph is never touched.

What is proved:

* labels and relationship types come from the OWL TBox (itself generated from the spec);
* the property-graph plan has exactly the RDF instance graph's nodes and edges, per class and
  per property (counted by SPARQL), and the database holds exactly the plan (every node,
  label, property and edge), counted again by Cypher;
* the load is idempotent and removes what is not in the plan;
* **mutation**: one deleted edge, one redirected edge (same counts!) and one renamed node in a
  throwaway namespace are each caught by the parity check, and a reload repairs them;
* every SPARQL-vs-SQL test of ``test_ontology.py`` has a Cypher-vs-SQL twin, on the fixture and
  on AdventureWorks DW, plus multi-hop queries (chunks under a category; resellers under a
  territory group with a business type; a graph + SQL hybrid);
* the governed text-to-Cypher path: the guard, namespace scoping, read-only enforced by the
  server (Neo4j: a read transaction; Neptune: an IAM policy with ReadDataViaQuery only), the row
  cap, the timeout, and the golden reference Cypher equals SQL.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from pathlib import Path

import pytest

pytest.importorskip("rdflib")
pytest.importorskip("pyshacl")

from rdflib import OWL, RDF, RDFS, SKOS  # noqa: E402
from test_ontology import MINI  # noqa: E402

from agentic_reporting.agents.sales_chat import text_to_cypher as t2c  # noqa: E402
from agentic_reporting.core.providers.base import LLMResponse  # noqa: E402
from agentic_reporting.core.providers.fake import FakeCypherProvider  # noqa: E402
from agentic_reporting.data import graphdb  # noqa: E402
from agentic_reporting.data import ontology as onto  # noqa: E402
from agentic_reporting.data.documents import slug  # noqa: E402
from agentic_reporting.data.schema_graph import build_schema_graph, link  # noqa: E402
from agentic_reporting.data.values import build_value_index  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
AW = ROOT / "samples" / "adventureworks.sqlite"
NS = {"mini": "TestKGMini", "adventureworks": "TestKGAw"}
MUTANT = "TestKGMutant"
SCHEMA = graphdb.build_schema()
READER_ACTIONS = list(graphdb.NEPTUNE_READER_ACTIONS)


# --- fixtures ------------------------------------------------------------------------------

@pytest.fixture(scope="session")
def mini_db(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("graphdb") / "mini.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(MINI)
    conn.commit()
    conn.close()
    return path


@pytest.fixture(scope="session", params=["mini", "adventureworks"])
def db(request, mini_db) -> tuple[str, Path]:
    if request.param == "mini":
        return "mini", mini_db
    if not AW.is_file():
        pytest.skip("samples/adventureworks.sqlite not built (python samples/load_adventureworks.py)")
    return "adventureworks", AW


_RDF: dict[Path, object] = {}


def rdf(path: Path):
    """The RDF graph the plan is made from: instances + SKOS vocabulary (no TBox)."""
    if path not in _RDF:
        g = onto.build_instances(path)
        g += onto.build_vocabulary()
        _RDF[path] = g
    return _RDF[path]


@pytest.fixture(scope="session")
def backend():
    kind = graphdb.env_backend()
    if kind is None:
        pytest.skip("no graph database: set NEPTUNE_GRAPH_ID, or NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD")
    pytest.importorskip("boto3" if kind == "neptune" else "neo4j")
    b = graphdb.connect_backend()
    yield b
    for ns in [*NS.values(), MUTANT]:
        graphdb.drop(b, ns)
    b.close()


_LOADED: dict[str, graphdb.CypherKG] = {}


@pytest.fixture(scope="session")
def kg(backend, db) -> graphdb.CypherKG:
    name, path = db
    if name not in _LOADED:
        graphdb.load(backend, graphdb.build_lpg(path), NS[name])
        _LOADED[name] = graphdb.CypherKG(backend, NS[name])
    return _LOADED[name]


def sql(path: Path, query: str, *args) -> list[tuple]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return conn.execute(query, args).fetchall()
    finally:
        conn.close()


def col1(path: Path, query: str, *args) -> set[str]:
    return {r[0] for r in sql(path, query, *args)}


# --- the schema comes from the ontology (offline) -----------------------------------------------

def test_relationship_types_and_identifiers() -> None:
    assert graphdb.rel_type("inProductSubcategory") == "IN_PRODUCT_SUBCATEGORY"
    assert graphdb.rel_type("mentions") == "MENTIONS"
    for bad in ("a b", "X`) DETACH DELETE n //", "1abc", ""):
        with pytest.raises(ValueError):
            graphdb.ident(bad)


def test_schema_comes_from_the_tbox() -> None:
    tbox, spec = onto.build_tbox(), onto.load_spec()
    classes = {graphdb.local(c) for c in tbox.subjects(RDF.type, OWL.Class)}
    assert set(SCHEMA.labels) == classes
    assert SCHEMA.labels["Product"] == ["Product", "ProductTaxonomyLevel", "BusinessEntity"]
    props = {graphdb.rel_type(graphdb.local(p)) for p in tbox.subjects(RDF.type, OWL.ObjectProperty)}
    assert set(SCHEMA.rel_types) == props | {"NARROWER"}
    assert set(SCHEMA.hierarchy) == {graphdb.rel_type(r.prop) for r in spec.relations if r.hierarchical}
    assert SCHEMA.max_depth == 3                     # state → region → country → group
    assert ("Reseller", "LOCATED_IN", "StateProvince") in SCHEMA.edges
    chains = [[c for c, _ in ch] for ch in SCHEMA.chains()]
    assert ["StateProvince", "SalesTerritoryRegion", "SalesTerritoryCountry", "SalesTerritoryGroup"] in chains


def _rdf_counts(g) -> tuple[Counter, Counter]:
    """Nodes per class and edges per property, counted by SPARQL on the RDF graph (not the plan)."""
    tbox = onto.build_tbox()
    nodes: Counter = Counter()
    for cls in tbox.subjects(RDF.type, OWL.Class):
        n = int(next(iter(g.query(f"SELECT (COUNT(DISTINCT ?x) AS ?n) WHERE {{ ?x a <{cls}> }}")))[0])
        if n:
            nodes[graphdb.local(cls)] = n
    rels: Counter = Counter()
    hier = 0
    for p in tbox.subjects(RDF.type, OWL.ObjectProperty):
        n = len(set(g.subject_objects(p)))
        if n:
            rels[graphdb.rel_type(graphdb.local(p))] = n
        if (p, RDFS.subPropertyOf, SKOS.broader) in tbox:
            hier += n
    narrower = len(set(g.subject_objects(SKOS.narrower))) - hier
    if narrower:
        rels["NARROWER"] = narrower
    return nodes, rels


def test_plan_has_the_rdf_graphs_nodes_and_edges(db) -> None:
    _, path = db
    g = rdf(path)
    plan = graphdb.build_lpg(path)
    nodes, rels = _rdf_counts(g)
    by_class = Counter(n.labels[0] for n in plan.nodes.values())
    assert by_class == nodes
    assert plan.rel_counts() == rels
    # every value's broader link is one hierarchy edge (it is not stored twice)
    values = {str(s) for s in g.subjects(SKOS.prefLabel) if str(s) in plan.nodes}
    broader = {(str(a), str(b)) for a, b in g.subject_objects(SKOS.broader) if str(a) in values
               and plan.nodes[str(a)].labels[-1] == "BusinessEntity"}
    assert broader == {(a, b) for t, a, b in plan.rels if t in SCHEMA.hierarchy}


def test_adventureworks_counts() -> None:
    if not AW.is_file():
        pytest.skip("samples/adventureworks.sqlite not built")
    plan = graphdb.build_lpg(AW)
    # 1621 / 3105 until ADR-0014: 5 company-total metrics added, 4 channel ambiguity groups
    # became 1 ("margin"): +5 - 3 nodes; NARROWER 8 → 2 and DERIVES_FROM +2 relationships.
    # 1623 / 3101 until the investigation document sources (specs/documents.yaml): +21 chunk
    # nodes (16 promotions, 5 data notes); each promotion chunk MENTIONS its promotion (+16).
    assert len(plan.nodes) == 1644 and len(plan.rels) == 3117
    c = plan.rel_counts()
    assert (c["LOCATED_IN"], c["HAS_BUSINESS_TYPE"], c["HAS_COLOUR"], c["MENTIONS"]) == (701, 701, 504, 370)


# --- the database equals the plan ---------------------------------------------------------------

def test_auth_is_enabled(backend) -> None:
    """A caller without credentials is turned away: a wrong password (Neo4j), an unsigned
    request (Neptune: every call must be signed with IAM)."""
    if backend.kind == "neo4j":
        import neo4j

        cfg = dict(graphdb.env_config())
        cfg["password"] = cfg["password"] + "-wrong"
        with pytest.raises(neo4j.exceptions.AuthError):
            graphdb.connect(cfg)
        return
    import boto3
    from botocore import UNSIGNED
    from botocore.config import Config

    anon = boto3.client("neptune-graph", region_name=backend.client.meta.region_name,
                        config=Config(signature_version=UNSIGNED))
    with pytest.raises(graphdb.GraphError):
        graphdb.NeptuneBackend(backend.graph_id, client=anon).read("RETURN 1 AS x")


def test_database_equals_the_plan(kg, db) -> None:
    _, path = db
    plan = graphdb.build_lpg(path)
    assert graphdb.diff(plan, graphdb.read_graph(kg.backend, kg.ns)) == []


def test_cypher_counts_equal_the_rdf_graph(kg, db) -> None:
    _, path = db
    nodes, rels = _rdf_counts(rdf(path))
    by_label, by_type = kg.counts()
    for cls, n in nodes.items():                     # superclass labels add up their subclasses
        assert by_label[cls] >= n
    plan = graphdb.build_lpg(path)
    assert by_label == plan.node_counts()
    assert by_type == rels


def test_uniqueness_constraint_holds(kg) -> None:
    """A second node with a loaded node's key is refused: the iri constraint (Neo4j), the node
    id ``<namespace>/<iri>`` (Neptune)."""
    iri = next(iter(r["i"] for r in kg.rows(f"MATCH (n:{kg.ns}) RETURN n.iri AS i LIMIT 1")))
    key = "iri: $i" if kg.backend.kind == "neo4j" else "`~id`: $i"
    with pytest.raises(graphdb.GraphError):
        kg.backend.write(f"CREATE (:{kg.ns} {{{key}}})",
                         i=iri if kg.backend.kind == "neo4j" else f"{kg.ns}/{iri}")


def test_load_is_idempotent_and_removes_strays(backend, mini_db) -> None:
    plan = graphdb.build_lpg(mini_db)
    first = graphdb.load(backend, plan, MUTANT)
    again = graphdb.load(backend, plan, MUTANT)
    assert again == {**first, "deleted_nodes": 0, "deleted_relationships": 0}
    backend.write(f"CREATE (:{MUTANT}:Product {{iri: 'stray', name: 'stray'}})")
    backend.write(f"MATCH (a:{MUTANT} {{iri: $a}}), (b:{MUTANT} {{iri: $b}}) "
                  "CREATE (a)-[:HAS_COLOUR]->(b)",
                  a=sorted(plan.nodes)[0], b=sorted(plan.nodes)[1])
    backend.write(f"MATCH (n:{MUTANT} {{iri: $a}}) SET n:Reseller", a=sorted(plan.nodes)[2])
    assert graphdb.diff(plan, graphdb.read_graph(backend, MUTANT)) != []
    fixed = graphdb.load(backend, plan, MUTANT)
    assert fixed["deleted_nodes"] == 1 and fixed["deleted_relationships"] == 1
    assert graphdb.diff(plan, graphdb.read_graph(backend, MUTANT)) == []


# --- mutation: the parity check catches a broken graph ------------------------------------------

MUTATIONS = {
    "drop one edge": "MATCH (:{ns})-[r:IN_PRODUCT_CATEGORY]->(:{ns}) WITH r LIMIT 1 DELETE r",
    "redirect one edge (counts unchanged)": """
        MATCH (s:{ns})-[r:IN_PRODUCT_CATEGORY]->(c:{ns}) WITH s, r, c LIMIT 1
        MATCH (other:ProductCategory:{ns}) WHERE other <> c WITH s, r, other LIMIT 1
        DELETE r CREATE (s)-[:IN_PRODUCT_CATEGORY]->(other)""",
    "rename one node": "MATCH (n:ProductSubcategory:{ns}) WITH n LIMIT 1 SET n.name = n.name + ' (edited)'",
    "drop one label": "MATCH (n:Reseller:{ns}) WITH n LIMIT 1 REMOVE n:Party",
}


@pytest.mark.parametrize("mutation", sorted(MUTATIONS))
def test_mutation_breaks_parity(backend, mini_db, mutation: str) -> None:
    plan = graphdb.build_lpg(mini_db)
    graphdb.load(backend, plan, MUTANT)
    assert graphdb.diff(plan, graphdb.read_graph(backend, MUTANT)) == []
    backend.write(MUTATIONS[mutation].format(ns=MUTANT))
    found = graphdb.diff(plan, graphdb.read_graph(backend, MUTANT))
    assert found, f"{mutation} was not caught"
    if mutation.startswith("redirect"):
        assert not [f for f in found if f.startswith(("label", "type"))]    # counts alone miss it
        assert any(f.startswith("edge missing") for f in found)
        assert any(f.startswith("edge not in plan") for f in found)
    graphdb.load(backend, plan, MUTANT)                                      # a reload repairs it
    assert graphdb.diff(plan, graphdb.read_graph(backend, MUTANT)) == []


# --- Cypher over the graph = SQL over the warehouse (twins of test_ontology.py) -----------------

def test_product_rollup_to_category_matches_sql(kg, db) -> None:
    _, path = db
    for (cat,) in sql(path, "SELECT EnglishProductCategoryName FROM DimProductCategory"):
        expected = col1(path, """SELECT DISTINCT p.EnglishProductName FROM DimProduct p
            JOIN DimProductSubcategory s ON p.ProductSubcategoryKey = s.ProductSubcategoryKey
            JOIN DimProductCategory c ON s.ProductCategoryKey = c.ProductCategoryKey
            WHERE c.EnglishProductCategoryName = ?""", cat)
        assert kg.members("Product", "ProductCategory", cat) == expected, cat


def test_model_count_per_subcategory_matches_sql(kg, db) -> None:
    _, path = db
    expected = dict(sql(path, """SELECT s.EnglishProductSubcategoryName, COUNT(DISTINCT p.ModelName)
        FROM DimProduct p JOIN DimProductSubcategory s ON p.ProductSubcategoryKey = s.ProductSubcategoryKey
        WHERE p.ModelName IS NOT NULL GROUP BY 1"""))
    assert kg.count_by_parent("ProductModel", "inProductSubcategory") == expected


def test_territory_rollup_matches_sql_and_the_value_index(kg, db) -> None:
    _, path = db
    direct = build_value_index(path, build_schema_graph(path)).pairs[
        ("DimGeography.StateProvinceName", "DimSalesTerritory.SalesTerritoryGroup")]
    for (grp,) in sql(path, "SELECT DISTINCT SalesTerritoryGroup FROM DimSalesTerritory"):
        expected = col1(path, """SELECT DISTINCT g.StateProvinceName FROM DimGeography g
            JOIN DimSalesTerritory t ON g.SalesTerritoryKey = t.SalesTerritoryKey
            WHERE t.SalesTerritoryGroup = ?""", grp)
        got = kg.members("StateProvince", "SalesTerritoryGroup", grp)
        assert got == expected == {s for s, gr in direct if gr == grp}, grp


def test_resellers_under_a_territory_match_sql(kg, db) -> None:
    _, path = db
    for level in ("SalesTerritoryCountry", "SalesTerritoryGroup", "SalesTerritoryRegion"):
        for (place,) in sql(path, f"SELECT DISTINCT {level} FROM DimSalesTerritory"):
            expected = col1(path, f"""SELECT DISTINCT r.ResellerName FROM DimReseller r
                JOIN DimGeography g ON r.GeographyKey = g.GeographyKey
                JOIN DimSalesTerritory t ON g.SalesTerritoryKey = t.SalesTerritoryKey
                WHERE t.{level} = ?""", place)
            assert kg.related_under("Reseller", "locatedIn", level, place) == expected, place


def test_colour_within_category_matches_sql(kg, db) -> None:
    _, path = db
    for (cat,) in sql(path, "SELECT EnglishProductCategoryName FROM DimProductCategory"):
        in_cat = kg.members("Product", "ProductCategory", cat)
        for (colour,) in sql(path, "SELECT DISTINCT Color FROM DimProduct WHERE Color IS NOT NULL"):
            expected = col1(path, """SELECT DISTINCT p.EnglishProductName FROM DimProduct p
                JOIN DimProductSubcategory s ON p.ProductSubcategoryKey = s.ProductSubcategoryKey
                JOIN DimProductCategory c ON s.ProductCategoryKey = c.ProductCategoryKey
                WHERE c.EnglishProductCategoryName = ? AND p.Color = ?""", cat, colour)
            got = in_cat & kg.related_under("Product", "hasColour", "Colour", colour)
            assert got == expected, (cat, colour)


def test_graph_resolved_names_give_the_sql_total(kg, db) -> None:
    _, path = db
    checked = 0
    for (cat,) in sql(path, "SELECT EnglishProductCategoryName FROM DimProductCategory"):
        names = sorted(kg.members("Product", "ProductCategory", cat))
        (by_join,) = sql(path, """SELECT ROUND(SUM(f.SalesAmount), 2) FROM FactInternetSales f
            JOIN DimProduct p ON f.ProductKey = p.ProductKey
            JOIN DimProductSubcategory s ON p.ProductSubcategoryKey = s.ProductSubcategoryKey
            JOIN DimProductCategory c ON s.ProductCategoryKey = c.ProductCategoryKey
            WHERE c.EnglishProductCategoryName = ?""", cat)[0]
        marks = ",".join("?" * len(names)) or "NULL"
        (by_graph,) = sql(path, f"""SELECT ROUND(SUM(f.SalesAmount), 2) FROM FactInternetSales f
            JOIN DimProduct p ON f.ProductKey = p.ProductKey
            WHERE p.EnglishProductName IN ({marks})""", *names)[0]
        assert by_graph == pytest.approx(by_join, rel=1e-12) if by_join is not None else by_graph is None
        checked += by_join is not None
    assert checked >= 2


def test_name_resolution_matches_the_value_index(kg, db) -> None:
    _, path = db
    idx = build_value_index(path, build_schema_graph(path))
    for key, hits in idx.lookup.items():
        expected = {(idx.entities[o].column, v) for o, v in hits}
        assert kg.resolve_name(hits[0][1]) == expected, key


def test_ambiguous_names_are_the_value_index_ties(kg, db) -> None:
    _, path = db
    idx = build_value_index(path, build_schema_graph(path))
    ties = {" ".join(k) for k, hits in idx.lookup.items()
            if len({idx.entities[o].column for o, _ in hits}) > 1}
    assert kg.ambiguous_names() == ties
    assert "canada" in ties


def test_chunk_tags_match_the_hierarchy_and_sql(kg, db) -> None:
    _, path = db
    for (sub,) in sql(path, "SELECT EnglishProductSubcategoryName FROM DimProductSubcategory"):
        models = col1(path, """SELECT DISTINCT p.ModelName FROM DimProduct p
            JOIN DimProductSubcategory s ON p.ProductSubcategoryKey = s.ProductSubcategoryKey
            WHERE s.EnglishProductSubcategoryName = ? AND p.ModelName IS NOT NULL
            AND p.EnglishDescription IS NOT NULL""", sub)
        expected = {str(onto.chunk_iri(f"product:{slug(m)}")) for m in models}
        via_model = {c for m in kg.members("ProductModel", "ProductSubcategory", sub)
                     for c in kg.chunks_about("ProductModel", m)}
        assert kg.chunks_about("ProductSubcategory", sub) == expected == via_model, sub


@pytest.fixture(params=["mini", "adventureworks", "sales"])
def any_db(request, mini_db, sales_db) -> Path:
    if request.param == "adventureworks" and not AW.is_file():
        pytest.skip("samples/adventureworks.sqlite not built")
    return {"mini": mini_db, "adventureworks": AW, "sales": sales_db}[request.param]


def test_metric_words_resolve_like_the_schema_linker(backend, mini_db, any_db: Path) -> None:
    """The metrics are in every loaded graph (the vocabulary); the fixture's graph answers."""
    from test_ontology import LINKER_GAPS

    if "mini" not in _LOADED:
        graphdb.load(backend, graphdb.build_lpg(mini_db), NS["mini"])
        _LOADED["mini"] = graphdb.CypherKG(backend, NS["mini"])
    k = _LOADED["mini"]
    sg = build_schema_graph(any_db)
    present = {d["name"] for _, d in sg.nodes(data=True) if d["kind"] == "metric"}
    assert present
    for u, v, d in sg.edges(data=True):
        if d["kind"] == "synonym_of":
            assert k.resolve_metric(sg.nodes[u]["phrase"]) & present == {v[len("metric:"):]}
    disagree = set()
    for a in sg.graph["ambiguous"]:
        for phrase in a["phrases"]:
            assert k.resolve_metric(phrase) & present == set(a["options"]), phrase
            clarify = link(f"{phrase} last month", sg).clarify
            if not clarify or {o["metric"] for o in clarify["options"]} != set(a["options"]):
                disagree.add(phrase)
    assert disagree <= LINKER_GAPS


# --- multi-hop ------------------------------------------------------------------------------------

def test_chunks_under_a_category_match_sql(kg, db) -> None:
    """Chunk → model → subcategory → category, three hops."""
    _, path = db
    for (cat,) in sql(path, "SELECT EnglishProductCategoryName FROM DimProductCategory"):
        models = col1(path, """SELECT DISTINCT p.ModelName FROM DimProduct p
            JOIN DimProductSubcategory s ON p.ProductSubcategoryKey = s.ProductSubcategoryKey
            JOIN DimProductCategory c ON s.ProductCategoryKey = c.ProductCategoryKey
            WHERE c.EnglishProductCategoryName = ? AND p.ModelName IS NOT NULL
            AND p.EnglishDescription IS NOT NULL""", cat)
        expected = {str(onto.chunk_iri(f"product:{slug(m)}")) for m in models}
        assert kg.chunks_under("ProductCategory", cat) == expected, cat


# Found 19 Nov 2026, not fixed: the graph keys a reseller by its NAME (a value of
# DimReseller.ResellerName), and two names are two resellers each, in different places and
# with different business types. A question that combines place and type over such a name joins
# attributes of two different resellers. Fix: key resellers by ResellerKey in the spec.
DUPLICATE_RESELLER_NAMES = {"Friendly Bike Shop", "Sports Products Store"}


def test_resellers_under_a_group_with_a_business_type(kg, db) -> None:
    """Reseller → state → region → country → group, and reseller → business type."""
    _, path = db
    wrong = set()
    for (grp,) in sql(path, "SELECT DISTINCT SalesTerritoryGroup FROM DimSalesTerritory"):
        for (bt,) in sql(path, "SELECT DISTINCT BusinessType FROM DimReseller"):
            expected = col1(path, """SELECT DISTINCT r.ResellerName FROM DimReseller r
                JOIN DimGeography g ON r.GeographyKey = g.GeographyKey
                JOIN DimSalesTerritory t ON g.SalesTerritoryKey = t.SalesTerritoryKey
                WHERE t.SalesTerritoryGroup = ? AND r.BusinessType = ?""", grp, bt)
            got = kg.related_under_with("Reseller", "locatedIn", "SalesTerritoryGroup", grp,
                                        graphdb.Attribute("hasBusinessType", bt))
            assert expected <= got, (grp, bt)
            wrong |= got - expected
    assert wrong <= DUPLICATE_RESELLER_NAMES


def test_name_keyed_resellers_are_a_known_gap() -> None:
    """Pins the gap above on AdventureWorks: Sports Products Store is a Warehouse in France and a
    Specialty Bike Shop in California; the graph also calls it a Southwest Warehouse."""
    if not AW.is_file():
        pytest.skip("samples/adventureworks.sqlite not built")
    rows = sql(AW, """SELECT ResellerName, COUNT(*) FROM DimReseller GROUP BY 1 HAVING COUNT(*) > 1""")
    assert {r[0] for r in rows} == DUPLICATE_RESELLER_NAMES


def test_hybrid_resellers_in_a_group_selling_a_category(kg, db) -> None:
    """The graph resolves the places and products; the warehouse holds who sold what."""
    name, path = db
    if name != "adventureworks":
        pytest.skip("the fixture has no reseller sales")
    checked = 0
    for (grp,) in sql(path, "SELECT DISTINCT SalesTerritoryGroup FROM DimSalesTerritory"):
        resellers = sorted(kg.related_under("Reseller", "locatedIn", "SalesTerritoryGroup", grp))
        for (cat,) in sql(path, "SELECT EnglishProductCategoryName FROM DimProductCategory"):
            products = sorted(kg.members("Product", "ProductCategory", cat))
            expected = col1(path, """SELECT DISTINCT r.ResellerName FROM FactResellerSales f
                JOIN DimReseller r ON f.ResellerKey = r.ResellerKey
                JOIN DimGeography g ON r.GeographyKey = g.GeographyKey
                JOIN DimSalesTerritory t ON g.SalesTerritoryKey = t.SalesTerritoryKey
                JOIN DimProduct p ON f.ProductKey = p.ProductKey
                JOIN DimProductSubcategory s ON p.ProductSubcategoryKey = s.ProductSubcategoryKey
                JOIN DimProductCategory c ON s.ProductCategoryKey = c.ProductCategoryKey
                WHERE t.SalesTerritoryGroup = ? AND c.EnglishProductCategoryName = ?""", grp, cat)
            rm, pm = ",".join("?" * len(resellers)) or "NULL", ",".join("?" * len(products)) or "NULL"
            got = col1(path, f"""SELECT DISTINCT r.ResellerName FROM FactResellerSales f
                JOIN DimReseller r ON f.ResellerKey = r.ResellerKey
                JOIN DimProduct p ON f.ProductKey = p.ProductKey
                WHERE r.ResellerName IN ({rm}) AND p.EnglishProductName IN ({pm})""", *resellers, *products)
            assert expected <= got and got - expected <= DUPLICATE_RESELLER_NAMES, (grp, cat)
            checked += bool(expected)
    assert checked >= 8


# --- governed text-to-Cypher: the guard (offline) ------------------------------------------------

READS = [
    "MATCH (s:ProductSubcategory)-[:IN_PRODUCT_CATEGORY]->(:ProductCategory {name: 'Bikes'}) "
    "RETURN DISTINCT s.name",
    "MATCH (p:Product {name: 'Set of 4 CREATE DELETE'}) RETURN p.name",         # keywords inside a string
    "OPTIONAL MATCH (r:Reseller) WITH r LIMIT 3 RETURN count(r)",
    "MATCH (x:StateProvince)-[:IN_SALES_TERRITORY_REGION|IN_SALES_TERRITORY_COUNTRY*1..2]->"
    "(:SalesTerritoryCountry) RETURN x.name STARTS WITH 'A'",
    *[c for _, c in t2c.EXAMPLES],
]

REFUSED = {
    "create": ("CREATE (n:Product {name: 'x'}) RETURN n", "write or admin clause: CREATE"),
    "merge": ("MATCH (a:Product) MERGE (a)-[:HAS_COLOUR]->(:Colour {name: 'x'}) RETURN a", "MERGE"),
    "delete": ("MATCH (n:Reseller) DETACH DELETE n RETURN 1", "DELETE, DETACH"),
    "set": ("MATCH (n:Reseller) SET n.name = 'x' RETURN n", "SET"),
    "remove": ("MATCH (n:Reseller) REMOVE n:Party RETURN n", "REMOVE"),
    "call procedure": ("CALL db.labels() YIELD label RETURN label", "start with MATCH"),
    "call subquery": ("MATCH (n:Reseller) CALL { MATCH (m:Product) RETURN m } RETURN n", "CALL"),
    "apoc": ("MATCH (n:Reseller) RETURN apoc.text.join([n.name], ',')", "namespace: apoc"),
    "dbms": ("RETURN dbms.components()", "namespace: dbms"),
    "load csv": ("LOAD CSV FROM 'file:///x' AS r RETURN r", "LOAD"),
    "foreach": ("MATCH (n:Reseller) FOREACH (x IN [1] | SET n.a = x) RETURN n", "FOREACH"),
    "two statements": ("MATCH (n:Reseller) RETURN n; MATCH (m) DETACH DELETE m", "semicolon"),
    "comment": ("MATCH (n:Reseller) RETURN n.name // hi", "comment"),
    "parameter": ("MATCH (n:Reseller {name: $name}) RETURN n.name", "parameter"),
    "backtick": ("MATCH (n:`Reseller`) RETURN n.name", "backtick"),
    "no return": ("MATCH (n:Reseller)", "no RETURN"),
    "unknown label": ("MATCH (n:Customer) RETURN n.name", "unknown label"),
    "unknown type": ("MATCH (n:Reseller)-[:SOLD]->(p:Product) RETURN p.name", "unknown relationship"),
    "label expression": ("MATCH (n:Reseller|Product) RETURN n.name", "label expression"),
    "unbounded path": ("MATCH (a:StateProvince)-[:IN_SALES_TERRITORY_REGION*]->(b) RETURN b.name",
                       "upper bound"),
    "open upper bound": ("MATCH (a:StateProvince)-[*1..]->(b) RETURN b.name", "upper bound"),
    "too many hops": ("MATCH (a:StateProvince)-[*1..9]->(b) RETURN b.name", "upper bound"),
    "unbounded quantified path": ("MATCH ((a:Product)-[:HAS_MODEL]->(b:ProductModel)){1,} RETURN a.name",
                                  "quantified path"),
    "wrong end class": ("MATCH (r:Reseller)-[:LOCATED_IN]->(:SalesTerritoryCountry {name: 'France'}) "
                        "RETURN r.name", "no path (:Reseller)-[:LOCATED_IN]->(:SalesTerritoryCountry)"),
    "wrong direction": ("MATCH (s:ProductSubcategory)-[:IN_PRODUCT_SUBCATEGORY]->(m:ProductModel) "
                        "RETURN m.name",
                        "no path"),
    "start with a write": ("WITH 1 AS x CREATE (:Product) RETURN x", "CREATE"),
}


@pytest.mark.parametrize("cypher", READS)
def test_guard_accepts_read_queries(cypher: str) -> None:
    assert t2c.violations(cypher, SCHEMA) == []


@pytest.mark.parametrize("case", sorted(REFUSED))
def test_guard_refuses(case: str) -> None:
    cypher, why = REFUSED[case]
    with pytest.raises(t2c.CypherRefused, match=None) as e:
        t2c.guard(cypher, SCHEMA)
    assert why in str(e.value), str(e.value)


def test_scope_adds_the_namespace_to_labelled_nodes_only() -> None:
    q = ("MATCH (r:Reseller)-[:LOCATED_IN]->(s)-[:IN_SALES_TERRITORY_REGION]->"
         "(:SalesTerritoryRegion {name: 'x (y)'}) RETURN count(r)")
    assert t2c.scope(q, "NS") == ("MATCH (r:Reseller:NS)-[:LOCATED_IN]->(s)-[:IN_SALES_TERRITORY_REGION]->"
                                  "(:SalesTerritoryRegion:NS {name: 'x (y)'}) RETURN count(r)")


def test_names_must_be_the_resolved_ones_on_their_class() -> None:
    names = [{"value": "Road Bikes", "class": "ProductSubcategory", "also_a": []}]
    wrong_class = "MATCH (p:Product) WHERE p.name = 'Road Bikes' RETURN p.name"
    assert t2c.name_violations(wrong_class, names, SCHEMA) == [
        "'Road Bikes' is a ProductSubcategory, not a Product"]
    invented = t2c.name_violations("MATCH (s:StateProvince {name: 'Ontario'}) RETURN s.name", names, SCHEMA)
    assert invented and "'Ontario' is not one the question named" in invented[0]
    alt = [{"value": "France", "class": "SalesTerritoryRegion", "also_a": ["SalesTerritoryCountry"]}]
    as_country = "MATCH (c:SalesTerritoryCountry {name: 'France'}) RETURN c.name"
    assert t2c.name_violations(as_country, alt, SCHEMA) == []
    assert t2c.name_violations("MATCH (c:Territory {name: 'France'}) RETURN c.name", alt, SCHEMA) == []
    assert t2c.missing_names("MATCH (c:SalesTerritoryCountry) RETURN c.name", alt) == ["France"]


class _Scripted:
    """Returns the given Cypher answers in order (a model that needs a repair)."""

    name, model = "scripted", "scripted-1"

    def __init__(self, *answers: str) -> None:
        self.answers, self.calls = list(answers), []

    def complete(self, *, system, messages, max_tokens, schema=None, cache_system=True) -> LLMResponse:
        self.calls.append(messages)
        a = t2c.CypherAnswer(cypher=self.answers.pop(0))
        return LLMResponse(text=a.model_dump_json(), parsed=a, provider=self.name, model=self.model,
                           input_tokens=10, output_tokens=5, cost_usd=0.001, structured_mode="native")


def test_one_repair_names_the_broken_rule_then_refuses() -> None:
    names = [{"value": "Bikes", "class": "ProductCategory", "also_a": []}]
    good = ("MATCH (s:ProductSubcategory)-[:IN_PRODUCT_CATEGORY]->(:ProductCategory {name: 'Bikes'}) "
            "RETURN s.name")
    p = _Scripted("MATCH (s:ProductSubcategory) DETACH DELETE s RETURN 1", good)
    w = t2c.write_cypher("Which subcategories are in Bikes?", names, SCHEMA, p)
    assert w.cypher == good and w.repaired and w.cost_usd == pytest.approx(0.002)
    assert "DELETE" in p.calls[1][-1]["content"]                 # the repair names what was wrong
    p = _Scripted("MATCH (s:ProductSubcategory) RETURN s.name", "MATCH (s:ProductSubcategory) RETURN s.name")
    with pytest.raises(t2c.CypherRefused, match="'Bikes' is not used"):
        t2c.write_cypher("Which subcategories are in Bikes?", names, SCHEMA, p)


# --- governed text-to-Cypher: execution (server) ----------------------------------------------------

def test_the_server_refuses_a_write_on_the_read_path(kg) -> None:
    """Defence in depth: even a write that got past the guard is refused by the server. Neo4j:
    the read transaction ``run_read`` uses. Neptune: a caller holding only
    ``neptune-graph:ReadDataViaQuery`` + ``StartGraph`` (the chat role's policy; here a federation
    token with that policy) can read but not write."""
    write = f"CREATE (:{kg.ns} {{iri: 'x'}}) RETURN 1 AS one"
    if kg.backend.kind == "neo4j":
        with pytest.raises(graphdb.GraphError, match="(?i)access mode|read"):
            kg.backend.read_rows(write, 1, 5.0)
    else:
        reader = _neptune_reader(kg.backend)
        assert reader.read_rows("RETURN 1 AS one", 1, 5.0) == (["one"], [[1]])
        with pytest.raises(graphdb.GraphError, match="(?i)AccessDenied|not authorized"):
            reader.read_rows(write, 1, 5.0)
    assert not kg.rows(f"MATCH (n:{kg.ns} {{iri: 'x'}}) RETURN n.iri AS i")


def _neptune_reader(b: graphdb.NeptuneBackend) -> graphdb.NeptuneBackend:
    """A Neptune backend whose credentials allow only the reader actions on this graph."""
    import boto3

    region = b.client.meta.region_name
    arn = f"arn:aws:neptune-graph:{region}:{boto3.client('sts').get_caller_identity()['Account']}" \
          f":graph/{b.graph_id}"
    policy = {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": READER_ACTIONS, "Resource": arn}]}
    try:
        creds = boto3.client("sts").get_federation_token(
            Name="graph-reader", Policy=json.dumps(policy), DurationSeconds=900)["Credentials"]
    except Exception as e:  # noqa: BLE001 - a role session (CI) cannot ask for a federation token
        pytest.skip(f"no federation token for these credentials ({type(e).__name__}); the chat "
                    "role's read-only grant is pinned by infra/modules/app/tests instead")
    return graphdb.NeptuneBackend(b.graph_id, client=boto3.client(
        "neptune-graph", region_name=region, aws_access_key_id=creds["AccessKeyId"],
        aws_secret_access_key=creds["SecretAccessKey"], aws_session_token=creds["SessionToken"]))


def test_run_read_guards_scopes_and_caps(kg, db) -> None:
    name, _ = db
    target = t2c.GraphTarget(kg.backend, SCHEMA, kg.ns)
    with pytest.raises(t2c.CypherRefused):
        t2c.run_read(target, "MATCH (n:Reseller) DETACH DELETE n RETURN 1")
    res = t2c.run_read(target, "MATCH (n:BusinessEntity) RETURN n.name", row_cap=3)
    assert len(res.rows) == 3 and res.truncated and f":BusinessEntity:{kg.ns}" in res.cypher
    # scoping: the same query, unscoped, sees every loaded namespace
    scoped = t2c.run_read(target, "MATCH (n:ProductCategory) RETURN count(n)").rows[0][0]
    assert scoped == len(kg.rows(f"MATCH (n:ProductCategory:{kg.ns}) RETURN n.iri AS i"))


def test_run_read_stops_a_runaway_query(kg, db) -> None:
    name, _ = db
    if name != "adventureworks":
        pytest.skip("the fixture is too small to be slow")
    with pytest.raises(graphdb.GraphStopped):       # timeout (Neo4j) or memory cap (Neptune)
        t2c.run_read(t2c.GraphTarget(kg.backend, SCHEMA, kg.ns),
                     "MATCH (a:Reseller), (b:Reseller), (c:Reseller), (d:Reseller) RETURN count(*)",
                     timeout_s=0.5)


def test_prompt_examples_pass_the_guard_and_return_rows(kg, db) -> None:
    name, _ = db
    if name != "adventureworks":
        pytest.skip("the examples name AdventureWorks values")
    for q, c in t2c.EXAMPLES:
        res = t2c.run_read(t2c.GraphTarget(kg.backend, SCHEMA, kg.ns), c)
        assert res.rows and res.rows[0][0], q


def test_golden_reference_cypher_equals_sql(kg, db) -> None:
    """The golden set is consistent: its hand-written Cypher, through the governed path (value
    resolution, guard, scoping, read transaction), gives the SQL answer for every question."""
    from eval.cypher_eval import load_golden, run

    name, path = db
    if name != "adventureworks":
        pytest.skip("the golden questions are about AdventureWorks")
    questions = load_golden()
    fake = FakeCypherProvider({q["question"]: q["fake_cypher"] for q in questions})
    ctx = {"backend": kg.backend, "schema": SCHEMA, "ns": kg.ns, "db": path, "spec": onto.load_spec(),
           "idx": build_value_index(path, build_schema_graph(path)), "kg": kg}
    result = run(fake, None, questions, ctx, verbose=False)
    assert result["passed"] == result["total"] == 24, [q for q in result["questions"] if not q["ok"]]
    write = next(q for q in result["questions"] if q["kind"] == "write")
    assert write["guard_refused"]
