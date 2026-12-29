# The investigation team

It explains why a number changed between two periods: what changed, where, and what was recorded at the same time.
It never states a cause ([ADR-0035](../../../docs/adr/0035-multi-agent-investigations.md)).

A small team does it: a planner and four specialists for sales, the forecast, documents and relations. They run in one process
and share **typed state**, records with fixed fields.

Two words used here:
- **Cut (split):** the change divided by one thing, such as region or channel.
- **Stands out:** one part holds at least half of the change, and well more than the next one.

## Start reading here
1. `graph.py`: the steps of one run, with the picture of how they follow each other (LangGraph).
2. `investigator.py`: the way in for a question. `change.py`: the way in for a case, without a question.
3. `checker.py`: what a finding must pass.

## The flow
1. `gate.py` decides in code whether a question is an investigation. A case skips this: it knows its series and month.
2. Code measures the change and every cut of it (`cuts.py`, `code_first.py`). The specialists work at the same time (`agents/`).
3. `checker.py` reads every finding against its rows.
4. One more round, at most. Code picks it when a part stands out. If none does, the planner model picks (`planner/`).
5. `writer.py` writes the lines by code, and a model writes a short summary that code checks. `record.py` keeps the run.

## The files
| File | What it is |
|---|---|
| `graph.py` | The LangGraph graph: plan, work, check, one more round, write, record |
| `investigator.py` | What the chat calls for a "why" question |
| `change.py` | The typed way in for the control tower: a series, a month and a side |
| `gate.py` | Is this an investigation, and of what? Code only |
| `periods.py` | The two periods, from the question's words |
| `dims.py` | The cuts that are allowed, from `specs/investigate.yaml` |
| `cuts.py` | The numbers: one metric, two periods, one cut |
| `code_first.py` | Measures every cut and says which part stands out |
| `completeness.py` | Does a period run past the end of a source's data? |
| `forecast_evidence.py` | What the forecast expected, through the forecast's MCP tools |
| [`planner/`](planner/README.md) | The planner model: whom to ask, and what to look at next |
| [`agents/`](agents/README.md) | The four specialists |
| `checker.py` | The checker. Never a model |
| `lines.py`, `writer.py` | The lines by code, and the checked summary |
| `playbook.py` | Reads the team's rules, caps and prompts from `skills/investigate-a-change/` |
| `limits.py` | The bounds of one run: calls, dollars, seconds |
| `plan.py`, `tasks.py`, `run.py` | The shared types, and what one run holds |
| `record.py`, `wire.py` | What is stored about a run, and what the page gets |
| `warm.py` | Fills the caches before the work spreads over threads |
| `__main__.py` | Runs one investigation by hand |
| `agent.yaml`, `evals/gate.json` | The team's page of facts, and its questions for the release gate |
| [`long/`](long/README.md) | The same team as a job that survives a crash |

Its prompts are in `skills/investigate-a-change/prompts/`, beside the rules they belong to.

## Try it
Offline; every model step then falls back to its code rule:
```
python -m agentic_reporting.agents.investigation "Why did total sales fall in December 2013?" --state off
python -m eval.investigate_eval --fake
```
