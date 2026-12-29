# 1. Where do the numbers in a report come from?

**In one line:** Every number comes from a database query. The model only writes the sentences.

## The problem
A report is a set of numbers wrapped in sentences.
A language model writes good sentences, but it is unreliable with numbers.
It rounds, adds wrongly, remembers an old figure, or makes one up.
Nobody can sign off a report like that.

## What we chose

```mermaid
flowchart LR
    A[Report recipe file] --> B[Run one read-only query per section]
    B --> C[Turn each number into a named fact]
    C --> D[Model writes sentences from those facts only]
    D --> E[Draft section]
```

- A report is a recipe file: a title and a list of sections.
- Each section has one query, a writing instruction and a word limit.
- The model sees only its own section's facts. It never sees the database.
- Any sum or change is worked out in the query, not by the model.
- Three locks stop a query from changing data (table below).

| Lock | In plain words |
|---|---|
| 1. Query check | Only one SELECT statement, and no word that writes or deletes |
| 2. Read-only open | The database file is opened so it refuses every write |
| 3. Query-only switch | A second database switch that also refuses writes |

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Let the model look up or work out numbers | It rounds, adds wrongly, or invents a figure |
| Give the model the whole database | It could mix sections or touch data it should not |
| One model call for the whole report | One failure spoils it all; small calls fail locally |

## What it cannot do yet
- A section cannot use numbers from another section.
- A query returns at most 200 rows. A cut result is flagged to the model.

## Try it
```
python -m agentic_reporting.agents.report.run --spec specs/sales_mbr.yaml --db samples/sales.sqlite --provider fake
pytest -q tests/agents/report/test_spec.py tests/data/test_data.py
```

## In short
> "The model never does arithmetic. Each section runs one read-only query, and every number
> becomes a named fact. The model writes sentences from those facts only. A month-on-month
> change is worked out in SQL, not in a prompt."

## New words
| Word | Meaning |
|---|---|
| language model (LLM) | A program that writes text, such as Claude or Gemma |
| spec (recipe file) | A plain text file (YAML) that lists a report's sections, kept in git |
| SQL query | A request that reads rows from a database |
| SELECT | The SQL statement that only reads |
| read-only | Allowed to read, never to change |
| fact | One number from a query, with a name like `revenue[0]` |
| prompt | The text we send to the model |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**Status:** accepted · 2026-09-30

**Original title:** ADR-0001: Draft reports from query facts, never from the model's memory

### Context
A business report is a set of numbers wrapped in sentences. An LLM is good at the
sentences and unreliable at the numbers: it rounds, sums, remembers last quarter, or
invents a plausible figure. A report generator that lets the model "look up" or "work out"
numbers produces text nobody can sign off.

### Decision
A report is a **spec** (`specs/*.yaml`): a title and a list of sections. Each section is one
read-only `SELECT` plus a drafting instruction and a word limit. The spec is the template,
kept in git, reviewed like code, and versioned by the sha256 of its bytes.

For each section the pipeline runs the SQL (`data/query.py`), flattens every numeric cell into a
fact keyed `<column>[<row>]`, and hands the model only that section's rows and facts
(`draft.py`). The model returns prose plus the fact key of every number it used, validated
against a Pydantic schema. The model never sees other sections' data, never sees the
database, and never runs SQL.

**SQL contract per section.** Three locks keep a spec from writing:
1. `spec.validate_sql`: one statement, starts with `SELECT`/`WITH`, no comments, no
   `INSERT/UPDATE/DELETE/DROP/ATTACH/PRAGMA/...` keyword anywhere (deliberately blunt);
2. the database is opened with a read-only URI (`mode=ro`), so SQLite refuses writes and
   never creates a missing file;
3. `PRAGMA query_only = ON`.

Results are capped at 200 rows; a truncated result is flagged to the model.

### Consequences
* Computation lives in SQL, where it is reproducible and reviewable. "Month-on-month
  change" is a `LAG()` in the spec, not arithmetic in a prompt.
* Section-by-section drafting makes each call small and each failure local, and lets the
  graph checkpoint after every section (`agents/report/graph/`).
* A cross-section narrative ("revenue fell because the West region shrank") can only use
  numbers its own query returns. Sections cannot depend on each other yet.
* Tests: `tests/agents/report/test_spec.py`, `tests/data/test_data.py`.

</details>
