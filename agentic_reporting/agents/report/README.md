# The report agent

It writes a business review: a fixed list of sections, each from rows that code has read. Every number in the text
is checked against those rows. Then the run stops, and a person approves or rejects it. Nothing is published
before that.

Three words used here:
- **Spec:** a YAML file with the title and the sections; each section has one query and one instruction.
- **Skill:** a folder with a spec, its prompts, its extra rules and its tests ([ADR-0017](../../../docs/adr/0017-reports-as-skills.md)).
- **Gate:** the point where the run waits for a person ([ADR-0024](../../../docs/adr/0024-report-runs-roles-and-shared-records.md)).

## Start reading here
1. `graph/`: the steps of one run, and the picture of how they follow each other.
2. `draft.py`: the one model call per section.
3. `approval.py`: who may decide at the gate.

## The flow
1. A run starts from the command line (`run.py`) or from the web (`report_run.py`).
2. The graph loads the spec, runs the queries and fetches the forecasts.
3. A model drafts one section at a time. Code checks every number, and asks once for a repair.
4. The run stops at the gate. A person reads the page (`render_html/`), and approves, edits or rejects.
5. A yes writes the report as Markdown and as a web page, and one audit row.

## The files
| File | What it is |
|---|---|
| `graph/` | The steps of one run, from loading the spec to publishing |
| `draft.py` | One model call for one section, with its cost counted |
| `render.py` | The checked report as Markdown; a number without a source is replaced by `[unverified]` |
| `render_html/` | The checked report as one web page with tiles and charts |
| `skills.py` | Loads and checks a skill folder |
| `skill_checks.py` | A skill's extra rules, run after the number checker |
| `approval.py` | The one door for a decision: who may decide, and which edits are allowed |
| `reviews.py` | What the reviewer changed, section by section |
| `run.py` | The command line: start, resume, decide, list |
| `report_run.py` | One run started on the web, up to the gate |
| `report_rows.py` | The list of runs started on the web |
| `checkpoint.py` | Where a paused run is kept: a SQLite file, or a DynamoDB table |
| `prompts/` | The instruction every section's draft starts from |
| `agent.yaml` | What this agent is, may use, may spend and is tested on |
| `evals/gate.json` | The questions the release gate asks: four sections of one monthly review on the made-up sales data |
