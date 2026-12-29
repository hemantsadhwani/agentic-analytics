# Reading data

Everything the agents read comes through this folder: sales numbers, the names of things, forecasts and documents.
It has no agent in it. Almost all of it is plain code; a model reads pictures and scans in `ingest/`, and turns text
into vectors in `embeddings.py`.

Five words used here:
- **Fact:** one number of one query result, with a key such as `sales[0]`. The number checker looks numbers up in them.
- **Schema graph:** a map of the tables, their joins and the governed metrics. It holds no rows.
- **Knowledge graph:** a map of real things and how they relate: this model is in that category.
- **Vector:** a list of numbers that stands for the meaning of a text; near vectors mean similar texts.
- **Chunk:** a short piece of a document, with a stamp that says who may read it.

## Start reading here
1. `query.py`: one read-only query, and its facts.
2. `schema_graph/`: how the words of a question find the right tables.
3. `doc_search.py`: how a document search is ordered and who may read what.

## The flow
1. `schema_graph/` builds the map of the tables, from the database and `specs/metrics.yaml`.
2. `values.py` finds the names of a question in the data, as exact filters.
3. `query.py` runs the SQL, on the SQLite file or on the warehouse (`warehouse.py`).
4. `ontology/` and `graphdb/` turn the same specs and names into the knowledge graph.
5. `ingest/` fills the document index that `doc_search.py` searches.

## The files
| File | What it is |
|---|---|
| `query.py` | Runs one query read-only, and turns its numbers into facts |
| `spec.py` | Report specs: the title, the sections, and the rule that a section's SQL is one SELECT |
| `spec_digest.py` | A short digest per spec file: which version is this? |
| `schema_graph/` | The map of the tables, and the link from a question to it |
| `values.py` | The names in a question become exact filters |
| `forecast_source.py` | A report section's rows from a forecast tool, in the shape of SQL rows |
| `warehouse.py` | Reads the numbers from Aurora DSQL (a database that speaks Postgres, with no server to run) |
| `warehouse_write.py` | Writes rows to it in small batches, and says who may read them |
| `postgres_sql.py` | Translates a SQLite SELECT to Postgres |
| `sql_kinds.py` | Is a value in a query a whole number, a real number or text? |
| `ontology/` | The knowledge graph in open standards, generated from the specs |
| `graphdb/` | The same graph in a graph database, and the queries to it |
| `documents.py` | Splits the sources listed in `specs/documents.yaml` into chunks |
| `embeddings.py` | Text to a vector, with Bedrock or an offline stand-in |
| `doc_index.py` | The document index on Amazon S3 Vectors |
| `vectors_memory.py` | The same index inside the process, for tests and offline runs |
| `doc_search.py` | One search: the result types, the access rule, the order of the steps |
| `ingest/` | A file in a bucket becomes checked chunks in the index |
