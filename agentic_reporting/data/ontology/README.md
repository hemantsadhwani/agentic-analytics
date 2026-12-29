# The ontology

An **ontology** says what kinds of things exist and how they may relate: a product belongs to a subcategory, a
reseller is located in a state. This package generates it from `specs/`, in open web standards, together with the
real things found in one database ([ADR-0007](../../../docs/adr/0007-knowledge-graph-problem-and-ontology-layer.md)).

The standards, one line each:
- **RDF:** a graph written as short statements: this thing, this relation, that thing. **Turtle** (`.ttl`) is its text form.
- **OWL:** the classes and relations themselves. The part of the graph that holds them is the **TBox**.
- **SKOS:** word lists: names, synonyms, broader and narrower words.
- **SHACL:** rules that check a graph. **SPARQL:** the query language.
- The real things (this product, that state) are the **ABox**.

## Start reading here
1. `entity_spec.py`: `load_spec`, the source of everything else.
2. `files.py`: `generated`, the three files made from it.
3. `instances.py`: `full_graph`, with the real things added.

## The flow
1. `entity_spec.py` reads `specs/entities.yaml` and checks it.
2. `tbox.py`, `vocabulary.py` and `shapes.py` each generate one graph.
3. `files.py` writes them to `ontology/*.ttl`, and a test fails when those files are out of date.
4. `instances.py` adds the names, links and document chunks of one database.
5. `validation.py` checks the result, and `queries.py` asks it questions.

## The files
| File | What it is |
|---|---|
| `entity_spec.py` | The entity spec, read and checked |
| `terms.py` | The address of each thing in the graph |
| `tbox.py` | The classes and relations (OWL) |
| `vocabulary.py` | The metrics, their synonyms and the ambiguous words (SKOS) |
| `shapes.py` | What a valid graph looks like (SHACL) |
| `instances.py` | The real things of one database |
| `files.py` | The committed `.ttl` files: write, read, find the stale ones |
| `validation.py` | Checks a graph against the shapes |
| `queries.py` | Questions to the graph (SPARQL) |
| `cli.py`, `__main__.py` | The command `python -m agentic_reporting.data.ontology` |

Needs the optional extra `[ontology]`.
