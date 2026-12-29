# Chat: one question in, one checked answer out

A question about sales goes in. `ask` finds the names and dates in it, picks a route, and returns a
`ChatAnswer`: the text, the rows behind it, the query, and what was assumed. Code checks every number a
model writes. The rules behind each step are in the text at the top of `__init__.py`.

Three words used everywhere here:
- **Governed metric:** a number with one agreed formula and an owner, written in `specs/metrics.yaml`.
- **Schema graph:** the tables, columns, metrics and allowed joins of the database, as one graph.
- **Value index:** every name in the data ("Canada", "Bikes") and the column it belongs to.

## Start reading here
1. `pipeline.py`: `ask`, the outside of the path. It is one screen long.
2. `routing.py`: `answer_by_route`, which decides who answers.
3. `sql_answer.py`: `answer_from_sql`, the route most questions take.

## The flow
1. `pipeline.py` drops orders aimed at the assistant, fixes spelling, and calls the routes.
2. `routing.py` matches the words, asks back when they are unclear, and picks one route.
3. `sql_answer.py` turns time words into dates, gets the SQL written and run, and reads the rows.
4. Code writes the sentence when it can (`code_sentences.py`). Else a model does, and code checks it (`model_sentence.py`).
5. `pipeline.py` writes one line in the audit log and closes the trace.

## The files
| File | What it is |
|---|---|
| `pipeline.py` | `ask`: guards, routes, audit line, trace |
| `routing.py` | Which route answers: forecast, investigation, question reader, graph, documents or SQL |
| `answer.py` | `ChatAnswer`, what every route returns |
| `request.py` | What one question carries: its options, its database, its words as read |
| `database.py` | The schema graph and value index, built once, and the last day of the data |
| `words.py` | Which words code understood, and what to say about the rest |
| `sql_answer.py` | The SQL route: dates, query, rows, answer |
| `two_periods.py` | "This quarter against last year": the same SQL twice, then code subtracts |
| `code_sentences.py` | Sentences written by code, with no model call |
| `model_sentence.py` | A sentence written by a model, checked, with one repair |
| `documents.py` | The documents route |
| `wiring.py` | The models, documents and forecasts to ask with, chosen by name |
| `printing.py` | An answer as plain text |
| `cli.py`, `__main__.py` | The command `python -m agentic_reporting.agents.sales_chat.chat` |

`__init__.py` lists the names other folders may import. `time_words`, `without_spans` and `AuditLog` are on
that list because the investigation agent, the answer cache and the evals use them.
