# The schema graph

A database has many tables; a question needs two or three. The schema graph is a map of all of them: tables,
columns, joins and governed metrics. **Linking** means finding the part of the map that a question needs. Both are plain
code, and no data row is read ([ADR-0005](../../../docs/adr/0005-schema-graph-for-schema-linking.md)).

## Start reading here
1. The text at the top of `__init__.py`: the nodes, the edges and the linking rules.
2. `linker.py`: `link`, the three steps in order.
3. `build.py`: `build_schema_graph`.

## The flow
1. `build.py` reads the tables and joins from the database, and the metrics from `metrics_file.py`.
2. `metric_match.py` finds the metric the question names, or asks which one is meant (step 1).
3. `candidates.py` finds the tables and columns that its words point at (step 2).
4. `join_path.py` joins them, from many rows to one row only, so that no sum counts a row twice (step 3).
5. `linker.py` adds a confidence, and returns a `LinkResult`.

## The files
| File | What it is |
|---|---|
| `build.py` | The graph of one database, and the graph as JSON |
| `metrics_file.py` | Reads `specs/metrics.yaml`: metrics, ambiguous words, dimensions, views |
| `linker.py` | `link`: a question in, the tables it needs out |
| `metric_match.py` | Step 1: which metric? |
| `candidates.py` | Step 2: which tables and columns? |
| `join_path.py` | Step 3: which joins? |
| `link_result.py` | What a link returns, and why each part was picked |
| `words.py` | Cuts questions and column names into the same word stems |
| `__main__.py` | The command: write one database's graph as JSON |
