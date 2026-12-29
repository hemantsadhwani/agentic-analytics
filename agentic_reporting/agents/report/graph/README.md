# The steps of one report run

The run is a **LangGraph** graph: steps with arrows between them. After each step the state is saved (a
**checkpoint**), so a run can stop for a person, or crash, and go on later from the same place.
The picture and the reason for each step are in the text at the top of `__init__.py`.

## Start reading here
1. `build.py`: the ten steps, the arrows, and the three choices between them.
2. `state.py`: what the run carries.
3. `writing.py`: the steps before the gate.

## The flow
1. `load`, `query_all` and `fetch` read the spec, the rows and the forecasts.
2. `draft` writes one section and comes back until all are written.
3. `check` looks up every number; `repair` rewrites the failing sections once.
4. `gate` stops the run until a person decides.
5. `render` and `publish` write the report, or `reject` records the no.

## The files
| File | What it is |
|---|---|
| `build.py` | The steps, the arrows and the choices |
| `state.py` | The state, and `ReportRequest`: how a run is asked for |
| `writing.py` | The steps before the gate: load, query, fetch, draft, check, repair |
| `gate.py` | The pause for a person, and the check of an edited text |
| `publishing.py` | The steps after the gate, and the audit row |
| `problems.py` | Why a section fails, for the repair and for the reviewer |
| `trace_summaries.py` | What each step shows in the trace: counts, never the data |
