# 4. How does a scheduled report get made?

**In one line:** Fixed steps; the model writes each section; a person approves at the end.

## The idea
A report run follows fixed steps.
It runs each query, and fetches forecasts if the report has a forecast section.
Then the model writes one section at a time, and code checks every number.
A section with a bad number gets one more try.
Then the run pauses until an approver approves or rejects it.

## Picture

```mermaid
flowchart LR
    A[Load the report] --> B[Run queries and fetch forecasts]
    B --> C[Model writes a section]
    C --> D[Code checks numbers]
    D -- a number fails --> E[Fix it once]
    E --> D
    D --> F{Approver says yes?}
    F -- yes --> G[Publish and record]
    F -- no --> H[Record only]
```

## How it works here
- The steps are a LangGraph graph in `agentic_reporting/agents/report/graph.py`.
- The model replies in a fixed JSON shape, naming the source of each number.
- The run saves its state after every step, so a crash can resume.
- Only a user with the `approver` role may approve or reject.
- Every publish or reject writes one audit row.
- A budget caps the money and the number of model calls.

## Try it

```
python -m agentic_reporting.agents.report.run --skill monthly-business-review --provider fake
python -m agentic_reporting.agents.report.run --resume --thread <thread> --decision approve --role approver
pytest -q tests/agents/report/test_graph.py tests/agents/report/test_cli.py
```

## Common mistakes
- Writing all sections in one call. A crash loses everything.
- Asking the model again and again until it passes. It may never pass.
- Publishing as soon as the checks pass. Checks cannot judge if a sentence is fair.

## New words

| Word | Meaning |
|---|---|
| LangGraph | A library for building model workflows as graphs, with saves and pauses. |
| node | One step (one box) in the graph. |
| fact | One number from a query result, named by column and row: `revenue[0]`. |
| JSON | A simple text format for structured data. |
| structured output | The model must reply in a fixed JSON shape. |
| checkpoint | Saved state after each step, so a crashed run can resume. |
| human-in-the-loop | A person approves before an AI result takes effect. |
| role | A label on a user that says what they may do, like `approver`. |
| audit row | One record of a decision: who, what, when, which model, what cost. |
| budget | A limit on money and model calls for one run. |
| report (skill) | A folder under `skills/` with one query and one instruction per section. |
| query | One request to a database for data. |
| forecast | A number for a future month, made by the forecasting code. |

<details>
<summary>More detail (open when you need it)</summary>

> Updated 5 Dec 2026: the summary above reflects the current code; the text below is the original record.

A report run takes a spec (chapter 3), runs its queries, has the model write each section,
checks every number, waits for a person, then publishes and records the decision.

```mermaid
flowchart LR
    L[load spec<br/>validate + hash] --> Q[run every query<br/>read-only]
    Q --> D[draft one section<br/>model call]
    D -->|next section| D
    D --> C[check numbers<br/>code, no AI]
    C -->|a number failed, first time| R[repair that section<br/>once]
    R --> C
    C --> G{{human gate<br/>pause}}
    G -->|approve| P[render + publish<br/>file + audit row]
    G -->|reject| X[audit row only]
```

The steps are wired as a **LangGraph** graph (`agentic_reporting/agents/report/graph.py`). LangGraph is a
library for workflows that call models. Each box is a **node**; the arrows are **edges**.

### Step by step

1. **load**: validate the spec, compute its version (SHA-256), fix the report's timestamp.
2. **query_all**: run each section's SQL through the read-only path. Each result becomes a
   table of **facts**, keyed by column and row: `revenue[0] = 111850.2`.
3. **draft**: one model call per section. The model sees only that section's rows and facts.
4. **check**: code verifies every number in the text against that section's facts (chapter 5).
5. **repair**: a failing section is redrafted once, with the rejected numbers named.
6. **gate**: the run pauses for a person.
7. **render / publish**: write the report file and one audit row. **reject** writes only the row.

### Decision: the model returns structured output, not loose text

**The simple way.** Ask for a paragraph and use whatever comes back.

**What goes wrong.** You cannot tell which number the model meant to take from where. Parsing
free text for that is guesswork.

**What we do.** The model must reply in a fixed JSON shape, the same for every section:

```json
{"text": "Revenue was 111,850.2, down 9.8% on the prior month.",
 "numbers_used": [{"value": 111850.2, "fact_key": "revenue[0]"},
                  {"value": -9.8, "fact_key": "change_pct[0]"}]}
```

`numbers_used` is the model's own citation list: every number it wrote, and the fact it came
from. The checker does not trust it (it checks the text itself), but a citation that does not
match its fact is a failure too. The format is fixed for every report and every section; only
the facts change.

**How it is enforced.** The JSON shape is a Pydantic **schema**. It is sent to the model as a
**tool** definition, and the model is forced to "call" that tool, which makes it return valid
JSON. If a model cannot do that, the schema goes in the prompt and the reply is validated, with
one repair round-trip. (Chapter 7.)

**Where.** `agentic_reporting/agents/report/draft.py`, `core/providers/converse_provider.py`.

### Decision: one section per step, saved after each step

**The simple way.** Draft all sections in one long call or one loop in memory.

**What goes wrong.** The process crashes on section 4 (a network error, a pod restart).
Everything is lost, and the retry pays for sections 1 to 3 again.

**What we do.** Each section is its own step, and LangGraph saves the state after every step
to a **checkpoint** (a SQLite file, written synchronously). A crashed run resumes with
`--resume` at the section that failed. A model call that errors (a timeout, a server error)
is tried up to three times by a retry policy before the step gives up.

**In an enterprise.** The checkpoint store is Postgres (LangGraph has a Postgres saver), so any
worker can resume any run.

**Proof.** `tests/agents/report/test_cli.py::test_crash_then_resume_completes_without_redrafting`.

### Decision: repair once, then mark, never loop

**The simple way.** If a number fails, ask the model again until it passes.

**What goes wrong.** Some models never fix it. The loop burns money, or the run never ends.

**What we do.** One repair call per failing section, naming the rejected numbers. If it still
fails, the section goes to the person with the problem shown. If published anyway, each
unsupported number is replaced with `[unverified]`, visibly.

### Decision: a person approves every publish

**The simple way.** Publish automatically once the checks pass.

**What goes wrong.** The checker proves numbers came from the data. It cannot prove the
sentence is fair, the query was the right one, or that this report should go out today.
Those are judgement calls. In a regulated company, someone must own them.

**What we do.** The graph stops at a LangGraph `interrupt()`. The person sees a preview, any
unsupported numbers and any "this number's row or column is not named in its sentence"
warnings. They approve or reject, from another process or another day:

```
python -m agentic_reporting.agents.report.run --resume --thread <thread> --decision approve --role approver
```

This is **human-in-the-loop**. A `--no-gate` switch exists for tests and CI only.

**Who may approve.** Only a user with the `approver` role. One function,
`approval.decide`, checks it before the run moves; an optional four-eyes rule stops the
person who started a run from approving it (ADR-0024). **Honest gap:** on the command
line, `--user` and `--role` are claimed, not verified. Sign-in comes later.

**Proof.** `tests/agents/report/test_graph.py` (pause; approve writes a file and one row; reject writes no file),
`tests/agents/report/test_report_users.py` (role, four-eyes, refusals change nothing).

### Decision: every decision leaves an audit row

Each publish or reject writes one row: the report, the spec version, the model, the cost, the
number of model calls, how many numbers were checked, how many were unverified, who decided,
who started the run, and when. The run's ID is the row's key and the write is "create only", so
a step replayed after a crash cannot write a second row. The row goes to the state store
(SQLite locally, DynamoDB in the cloud).

**In an enterprise.** An append-only table that the application cannot update or delete
(database permissions), or a ledger database, shipped to the central log store.

**Where.** `agentic_reporting/core/audit.py`.

### Decision: a budget the run cannot exceed

`--max-usd` and `--max-llm-calls` cap a run. The budget is checked before every model call.
When it runs out, the remaining sections are marked "not drafted" and the run still goes to
the person, who sees exactly what was skipped. That is bounded autonomy for money.

**Where.** `agentic_reporting/core/budget.py`. **Proof.**
`tests/agents/report/test_graph.py::test_budget_stops_drafting_and_says_so`.

</details>

Next: [5. The number checker](05-the-number-checker.md)
