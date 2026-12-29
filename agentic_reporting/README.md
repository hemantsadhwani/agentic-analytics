# The product's Python package

Everything the sales product runs on the server, but for four parts that are deployed or run on their own:
`demand_agent/`, `forecasting/`, `sales_pipeline/` and `eval/` lie beside this folder.

One rule holds everywhere here: **no number reaches a person unless code has traced it to the data.** A model writes words. Code
checks them.

## Start reading here
1. [One case, file by file](../docs/guide/start_here.md): the control tower, from the watcher to the ticket.
2. `agents/README.md`: which agents there are, and what is in each folder.
3. `core/check.py`: the number checker that all of them use.

## The flow
1. Something starts the work: a person in the browser (`api/`), new sales data or the replay button (`workflows/tower/`).
2. An agent does it (`agents/<agent>/`). Its words come from `prompts/`, and its limits are in `agent.yaml`.
3. It reads the data only through `data/`: read-only queries, governed metrics, documents.
4. `core/` checks every number, counts every dollar and writes the trace.
5. A person decides where it matters: a report before it is published, a ticket before it is opened.

## The folders
| Folder | What is in it |
|---|---|
| [`agents/`](agents/README.md) | One folder for each agent: code, prompts, `agent.yaml`, tests |
| [`workflows/`](workflows/README.md) | Work that starts by itself and goes through several agents: the control tower |
| [`core/`](core/README.md) | What the agents share: models, checks, guards, tracing, state, sign-in, budgets, versions |
| [`data/`](data/README.md) | Reading the data: sales, names, forecasts, documents |
| [`api/`](api/README.md) | The web edge: every address, and who may call it |
| `release_record.json` | Which prompts, models, skills and specs this version holds. Written by code: `python -m agentic_reporting.core.release_record` |

`demand_agent/` is not in here on purpose. It belongs to another team, so the two share no code path but a few parts of `core/`.
