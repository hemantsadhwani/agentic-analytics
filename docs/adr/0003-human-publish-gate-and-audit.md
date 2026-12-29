# 3. Who says yes before a report goes out?

> The Kubernetes files named at the end of this page (`deploy/k8s`) were removed on 29 Dec 2026; the last commit that held them is
> d6859a0. The pause, the approver role and the audit row are the same.

**In one line:** A person approves every report, and every decision is written down once.

## The problem
The checker proves the numbers came from a query.
It cannot tell if the words are fair, or if the right query was used.
Whether this week's report goes out at all is a human decision.
In a regulated or board-facing setting, that decision must be recorded.

## What we chose

```mermaid
flowchart LR
    A[Checked draft] --> B[Run pauses and saves its state]
    B --> C{An approver decides}
    C -- approve --> D[Report file is written]
    C -- reject --> E[Nothing is published]
    D --> F[One audit row]
    E --> F
```

- The run stops before publishing, saves itself, and exits.
- The answer can come later, from another process or another day.
- Only a user with the approver role may approve or reject.
- Approve writes this run's own report files to the file store. Reject writes nothing.
- Both write exactly one audit row, even if a step is replayed after a crash.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Publish on its own once checks pass | Fairness and timing need a person; kept for tests only |
| Keep the paused run in memory | It would not survive a crash or a wait of a day |

## What it cannot do yet
- On the command line, the user's name and role are typed in, not checked. On the web page, people sign in (ADR-0025).
- The four-eyes rule (someone else must approve) is off unless switched on. It is on in the cloud.

## Try it
```
python -m agentic_reporting.agents.report.run --spec specs/sales_mbr.yaml --db samples/sales.sqlite
python -m agentic_reporting.agents.report.run --resume --thread <t> --decision approve --role approver
```

## In short
> "The graph pauses before publishing and saves its state, so an approver can decide tomorrow
> from another machine. Only a user with the approver role may decide. Either way, exactly one
> audit row is written, even if a step is replayed after a crash."

## New words
| Word | Meaning |
|---|---|
| gate | The point where the run waits for a person |
| checkpoint | The saved state of a paused run |
| thread | The id of one report run |
| audit row | One record of a decision: who started, who decided, what, which model, what cost |
| role, approver | A permission; an approver may publish or reject a report |
| file store | Where report files go: a local folder, or S3 in the cloud |
| four-eyes rule | The person who started a run may not approve it |
| replay | Running a step again after a crash |
| graph | The list of steps a report run goes through (built with LangGraph) |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

> Updated 5 Dec 2026: the summary above reflects the current code; the text below is the original record.

**Status:** accepted · 2026-09-30

**Original title:** ADR-0003: A human approves every publish, and every decision leaves an audit row

### Context
The checker proves numbers came from a query. It cannot tell whether the prose is fair,
whether the right query was used, or whether this week's report should go out at all.
That is a human decision, and in a regulated or board-facing setting it must be recorded.

### Decision
* The graph stops at a LangGraph `interrupt()` in the `gate` node, after checking and
  repair, before rendering. The CLI prints `PAUSED thread=<t> (publish?)`, a preview, and
  any unsupported numbers, then exits. State is checkpointed to SQLite with
  `durability="sync"`, so the approval can come from another process or another day
  (`--resume --thread <t> --decision approve|reject`).
* Approve renders and writes `reports/<spec>/<YYYY-MM-DD>.md`. Reject writes nothing.
* Both write **one** row to an `audit` table in the same SQLite file (`audit.py`): thread,
  spec, spec version (sha256 of the YAML bytes), provider, model, estimated USD, LLM calls,
  sections, numbers checked, unverified count, decision, decided_by (`$REPORT_APPROVER`),
  published path, timestamp. `thread` is the primary key and the insert is
  `INSERT OR IGNORE`, so a node replayed after a crash cannot write a second row.
* The published report's footer repeats spec version, provider/model, cost and decision.
* `--no-gate` exists for CI and evals. It auto-publishes, marks anything unsupported as
  `[unverified]`, and records `decision = "auto (--no-gate)"`. It is never used in the
  Kubernetes CronJob (`deploy/k8s/README.md` explains the trade-off).

### Consequences
* `REPORT_APPROVER` is self-declared. There is no authentication or RBAC on who may
  approve; in Kubernetes the effective control is who holds `pods/exec`.
* One report per spec per day: a second approved run on the same day overwrites the file
  (the audit keeps both rows, with different threads).
* Tests: `tests/agents/report/test_graph.py` (pause, approve → file + one row, reject → no file + one
  row, idempotent insert), `tests/agents/report/test_cli.py` (crash → `--resume` completes without
  re-drafting finished sections).

</details>
