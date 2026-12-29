# The sales chat

A person asks a question about sales. The chat answers from the company's own data, and shows how it
got the answer. Code finds the names, the dates and the tables. A model only writes text or a query, and
code checks both before anybody sees them.

Three words used everywhere here:
- **Governed metric:** a number with one agreed formula and an owner, written in `specs/metrics.yaml`.
- **Route:** the way a question is answered: sales tables, forecasts, the name graph or documents.
- **Block:** one typed piece of the answer that the page draws, such as a tile, a chart or a table.

## Start reading here
1. [`chat/`](chat/README.md): `ask`, the whole path of one question. The text at the top of its `__init__.py` gives the rules.
2. [`session/`](session/README.md): `ask_as`, the same path for a signed-in person with a conversation.
3. [`blocks/`](blocks/README.md): how the answer becomes what the page shows.

## The flow
1. `session/` checks the person's limits, then turns the message into one full question (`followup/`, `memory.py`, `preferences.py`).
2. `chat/` finds names, dates, the metric and the tables in code (`timeframe.py`, `../../data/values.py`, `../../data/schema_graph/`).
3. It picks the route: forecasts (`forecast_chat/`), names (`graph_chat.py`), documents (`rag.py`), else sales tables.
4. For sales tables a model writes SQL (`sql_writer.py`), code checks every join (`sql_guard.py`), and the rows are read.
5. The answer's numbers are checked against the rows, then `blocks/` shapes it for the page.

## The files
| File | What it is |
|---|---|
| [`chat/`](chat/README.md) | The pipeline of one question: understand, ask back or refuse, query, answer, check |
| [`session/`](session/README.md) | One person's turn: limits, thread, saved words, follow-ups, then the pipeline |
| `ask.py` | A small command: a question to SQL rows, with no conversation and no written answer |
| [`followup/`](followup/README.md) | "and France?" becomes one full question, by code |
| `memory.py` | The words a person asked the chat to remember |
| `preferences.py` | One default scope per person, such as "always Canada" |
| `corrections.py` | Is this message a correction of the last answer, and of what? |
| `timeframe.py` | Time words become two exact dates, counted from the last date in the data |
| `compare.py` | Two periods with one query: the date swap and the subtraction |
| `period_check.py` | Is each value in a two-period answer said for its own period? |
| `understood.py` | "Understood as": how each word was read, in plain words |
| `reader.py` | The question reader: a tuned small model reads the words, code checks every part |
| `plain_json.py` | The call to that small model: its reply is read as JSON, and an invalid one is asked once more |
| `fallback.py` | A time limit around the reader: when it is slow or fails, the chat answers without it |
| `read_request.py` | The typed form the reader fills in, and its prompt |
| `metric_words.py` | Word rules that check the metric the reader chose |
| `sql_writer.py` | A model writes the SQL; code checks it, runs it read-only, asks for one repair |
| `sql_compile.py` | SQL written by code alone, from a reading that passed every check |
| `sql_guard.py` | Every join in the SQL must be a join the schema graph has |
| [`forecast_chat/`](forecast_chat/README.md) | Forecast questions: a model picks a forecast tool, code checks the pick |
| `graph_chat.py` | Questions about how names relate, answered from the knowledge graph |
| [`text_to_cypher/`](text_to_cypher/README.md) | A model writes a graph query; code refuses it unless it passes six rules |
| `rag.py` | Answers from documents, with citations that code checks (RAG: search first, then write) |
| `answer_cache.py` | The same question again, answered without a model. Off by default |
| `signals.py` | What an answer leaves as feedback: a failed check, a repair, a refusal, a limit, a correction |
| `chat_audit.py` | The audit log: one line per answer, each holding the hash of the line before |
| [`blocks/`](blocks/README.md) | The answer as typed blocks for the page |
| `prompts/` | The text each model is given, one file per prompt |
| `agent.yaml` | What this agent is, may use, may spend and is tested on |
| `evals/gate.json` | The questions the release gate asks this agent before prod |

`timeframe.py` stays one file that imports nothing from this package: `infra/finetune_evidence/pack_bundle.py`
copies it alone to another machine.
