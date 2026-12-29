# The four specialists of an investigation

When somebody asks "why did sales fall?", the planner (`../planner/`) hands out small jobs. Each job goes
to one of four specialists in this folder. A specialist gets one `Task` and returns a `Result` with
**findings**: a title, a few lines, a table and the queries behind them. Code writes every line and every
number. A model only picks what to look at, or which document to cite.

Two words used everywhere here:
- **Cut:** the total split by one thing, such as "by channel", for both periods.
- **Drill-down:** a cut inside one part of an earlier cut, such as "by country, inside Bikes".

## Start reading here
1. `run_task.py`: `execute`, which picks the specialist. Ten lines.
2. `forecast_check.py`: the simplest specialist: one tool call, no model.
3. `sales_analyst.py`: the main one, step by step.

## The flow
1. `execute` starts the specialist for the task and times it.
2. **Sales** splits the change into parts: standard cuts by code, extra cuts picked by a model (`sales_picks.py`).
3. **Forecast** compares the actual month with the forecast range.
4. **Documents** finds promotions and data notes of the two periods (`promotions.py`), and a model cites them.
5. **Relationships** asks the knowledge graph what belongs to the part that moved.

## The files
| File | What it is |
|---|---|
| `run_task.py` | One task to its result |
| `sales_analyst.py` | Which cuts to run, and running them, each one once per investigation |
| `sales_picks.py` | What the model may choose, and code's check of the choice |
| `cut_report.py` | One cut as a finding: title, lines, table |
| `forecast_check.py` | Inside or outside the forecast range |
| `document_search.py` | The documents that may explain a change, with citations |
| `promotions.py` | Which promotions and notes count for these two periods, decided by code |
| `relations.py` | What belongs to a part, from the knowledge graph |
