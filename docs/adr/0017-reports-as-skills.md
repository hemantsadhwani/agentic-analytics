# 17. How is one report defined, so a new report needs no new code?

**In one line:** Each report is a **skill**: one folder with its queries, prompts, checks and
expected results. Adding a report means adding a folder.

## The problem
What one report knew was spread over four places: the spec file, the golden file for the
test, the approved example, and Python. The same "report month" SQL was pasted into six
sections, so one change meant six edits. Adding a report meant knowing all four places.

## What we chose

```mermaid
flowchart LR
    A[One folder per report, in the skills folder] --> B[Loader checks the paths and files]
    M[specs/metrics.yaml: one meaning per business word] --> B
    B --> C[The same report spec as before]
    C --> D[Same SQL guard, same report graph]
    D --> E[Number checker, then the skill's extra rules]
    E --> F[Human gate, then the report]
```

- One folder per report: `SKILL.md`, `report.yaml`, `sql/`, `prompts/`, `checks.yaml`, `golden.json`, `CHANGELOG.md`.
- The loader builds the same report spec a plain YAML file gives, so every later step is unchanged.
- Only files under `prompts/` reach the model.
- A skill is data, not code: there is no Python inside a skill.
- A skill can add checks, never loosen the number checker. No `golden.json`, no merge.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| A `checks.py` file per skill | Code in a skill could loosen a check, or run anything with the product's rights |
| A chat model picks which report to run | It adds a way to fail and buys nothing yet |
| Load skills from uploads | It would skip the review a pull request gives |

## What it cannot do yet
- No warning when a paused run's skill has changed on disk.
- No shared prompt text across skills: the money rules are copied in each skill.
- A new kind of page element (not just a new report) still needs a Python change.

## Try it
```
python -m agentic_reporting.agents.report.skills list
python -m agentic_reporting.agents.report.run --skill quarterly-business-review --provider fake
pytest -q tests/agents/report/test_skills.py tests/agents/report/test_skill_lint.py
```

## In short
> "Each report is a folder: SQL files, prompt files, extra checks and a golden file. The
> loader turns it into the same spec the pipeline already ran, so the guards and the number
> checker do not change. I built the quarterly report with no Python change. A skill can add
> rules, but it can never loosen the number checker."

## New words
| Word | Meaning |
|---|---|
| skill | One folder that holds everything one report needs |
| spec | The checked description of a report: title, sections, queries, prompts |
| frontmatter | The few lines at the top of `SKILL.md` that hold its name, owner and schedule |
| directive | A marker in a SQL file, such as `{{ include: _period.sql }}`, that the loader replaces |
| governed metric | A business word (sales, profit) with one written SQL meaning, in `specs/metrics.yaml` |
| golden file | What the test expects a report to contain |
| lint | An automatic check of files before they are used |
| hash | A short code computed from file contents; any change gives a new code |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**Status:** accepted · 2026-12-05 (phase 1 and phase 2)

### Before this change
What one report knew was spread over four places:

* the **spec** (`specs/aw_monthly.yaml`, 264 lines). The same "report month" SQL block was
  pasted into six sections, and the same money-format sentence into six prompts;
* the **golden file** for the eval (the monthly report had none);
* the **approved example** in `docs/examples/`;
* **Python**, for anything the spec could not say.

A change to the report month meant six edits, and a seventh place could be missed. A
**skill** here means one folder that holds everything one report needs. The product reads it
only when that report runs.

### The folder
```
skills/monthly-business-review/
  SKILL.md       frontmatter: name, description, owner, schedule, audience
                 body: notes for a person or coding agent who runs or edits the skill
  report.yaml    title, description, db, style, sections; a section names files, not text
  sql/           one query per section, plus _period.sql (the report month, written once)
  prompts/       style.md (rules every section shares) and one prompt per section
  checks.yaml    the skill's extra rules
  golden.json    what the golden eval expects (sections present, facts cited)
  CHANGELOG.md   one line per change
```

### The rules of the loader
* **The loader returns the same `ReportSpec`** (`agentic_reporting/agents/report/skills.py`). It reads
  `report.yaml`, swaps each file reference for the file's text, expands includes, and adds
  `prompts/style.md` after each section's prompt (one blank line between). The result goes
  through the same Pydantic model as a YAML spec, so the SQL guard (`validate_sql`),
  `extra="forbid"` and every later graph step are unchanged.
* **Only files under `prompts/` reach the model.** `SKILL.md` is for people and for the
  catalog. The loader refuses a prompt file outside `prompts/` and a SQL file outside `sql/`.
* **Paths stay inside the skill.** No absolute path, no `..`, and the resolved file must be
  inside the folder it is named under.
* **Two directives, in SQL files only.** Any other `{{ ... }}` is an error. They live in one
  table (`DIRECTIVES`); phase 2 added the second as one more entry.
  * `{{ include: _period.sql }}` pastes a file from the skill's `sql/` folder, else from
    `skills/_shared/sql/`. Included text is not expanded again, so includes do not nest.
  * `{{ metric: total_sales }}` (phase 2) pastes the governed metric's SQL expression from
    `specs/metrics.yaml`, in brackets, read with the chatbot's own loader
    (`schema_graph.load_metrics`). If Finance changes the definition of gross margin, the
    reports and the chatbot change together. An unknown name fails the load.
* **The catalog reads only the frontmatter** of each `SKILL.md`. A folder whose name starts
  with `_` is not a skill (`_shared/` holds includes).
* **The version is a hash of the folder.** sha256 over every file in the skill folder (sorted
  by relative path; each file's path, length and bytes, with CRLF made LF so Windows and Linux
  agree), plus any `_shared` file it included, plus the expression text of each governed
  metric it uses (phase 2). A changed definition gives a new version in the footer and the
  audit row; an edit to a metric the skill does not use leaves the version alone (tested).
  It takes the place of the spec's sha256: same state field, same report footer, same audit
  column. The footer says `skill <name>` instead of `spec <name>`.
* **Running one:** `python -m agentic_reporting.agents.report.run --skill monthly-business-review`. The
  small specs `sales_mbr.yaml`, `ops_weekly.yaml` and the eval's `forecast_outlook.yaml` stay
  plain YAML; they are test fixtures.

### Two rules that never change
1. **Skills add checks; the number checker enforces.** `checks.yaml` can add forbidden words,
   facts that must be cited, and hedge words for forecast prose. It has no key that turns the
   number checker off or changes its tolerance, and every model is `extra="forbid"`, so a key
   such as `tolerance` or `skip_number_check` fails the load (tested). In the check step the
   number checker runs first, exactly as for a plain spec; the skill's problems are added to
   the same list. They get the same single repair and the same display at the human gate.
2. **No golden, no merge.** `tests/agents/report/test_skill_lint.py` fails if a skill has no `golden.json`,
   and `eval/report_eval.py` runs every `skills/*/golden.json` with the three fake providers.

### A skill is data, not code
There is no `checks.py` and no Python inside a skill. Two reasons:

* **A place to hide a loosened check.** Code in a skill could patch the checker, skip a
  section or rewrite a number after the check. A reviewer would have to read every skill's
  code to know the promise still holds. With data only, the promise is in one place:
  `check.py`.
* **A security surface.** Code in a folder is code the product runs. Anyone who can edit a
  skill could run anything with the product's rights. Data is read and validated, never run.

### Rejected
* **A `checks.py` per skill.** Flexible, but see "a skill is data" above.
* **A chat router that picks a skill.** Skills are chosen by name on the command line or a
  schedule. A model choosing which report to run adds a failure mode and buys nothing yet.
* **Loading skills from uploads.** A skill is reviewed in a pull request like code. An upload
  path would skip that review.

### Consequences
* The monthly report became `skills/monthly-business-review/` (7 sections). Its facts are
  unchanged: `tests/data/monthly_business_review_facts.json` holds every SQL section's columns
  and rows from the old spec, and a test compares them (skipped when AdventureWorks is not
  loaded). `specs/aw_monthly.yaml` is deleted.
* The shared rules in `prompts/style.md` were reworded to fit every section ("when the rows
  are for one month, say this month; when they list several months, name each month"). The
  real-model prose may differ from the approved example in `docs/examples/`; the facts do not.
* The fake provider opens forecast rows with "The forecast for each month follows.", as a real
  model is asked to, so the hedge rule can pass offline.
* The CI eval job now downloads AdventureWorks (pinned, cached), because the skill's golden
  runs on it.
* **Resume keeps what was loaded.** `load` runs once, at the start, and its result (spec,
  version, checks) is in the checkpoint. If a skill's files change while a run waits at the
  gate, the resumed run does not reload them and does not say they changed: it publishes what
  the reviewer saw, under the version that was loaded. This is how a changed spec file was
  already handled; a test pins it.
* **A broken rule is visible on the page** (phase 2). A section that still breaks a skill
  rule after the one repair is published with a line under it, "Rule not met: <rule>", in
  the Markdown and the HTML page, and the summary line counts it next to the unverified
  numbers ("0 unverified · 1 rule not met"; "2 rules not met" for more than one). An
  unverified number was already marked; a broken rule now is too. The CLI prints the same
  count, with the same singular and plural.

### Phase 2: metrics, the spine, and a second skill
* **A metric expression names its table in full** (`FactSales.SalesAmount`), so a query that
  uses `{{ metric: ... }}` must read that table without an alias. This is checked by running
  the SQL, not by the loader: `tests/agents/report/test_skill_lint.py` runs every SQL section of every skill
  on its sample database when the file is present, and a wrong use fails with SQLite's own
  message ("no such column: FactSales.SalesAmount"). A loader check would need a SQL parser
  (or a fragile regex) to tell `FROM FactSales` from `FROM FactSales AS f`; SQLite already
  knows. The cost: without the sample database the lint skips this check, and a wrong use
  fails at run time instead.
* **The same lint catches a misspelled `required_facts` column**: it compares each rule with
  the columns the query returns, or, for a forecast section, with the tool's column contract
  (`forecasting.contracts.COLUMNS`).
* **The monthly review moved onto the spine.** Every query reads the `FactSales` view. The
  headline (sales, gross margin percent, orders), territories (sales), categories and top
  models (sales, gross margin percent) use governed metrics. Three places keep their own
  arithmetic, on purpose: the decision rules (they need unrounded sums per channel and
  category, and the metric is rounded), the trend and the headline's internet share (splits
  by channel; no governed metric is a share). The snapshot of every query's rows passed
  unchanged.
* **The complete-through rule is written once** for both skills:
  `skills/_shared/sql/_complete_through.sql` (the earliest of the channels' last order
  dates, ADR-0014). Each skill's `_period.sql` builds on it: the monthly review takes that
  month, the quarterly review the latest complete calendar quarter.
* **The second skill, `skills/quarterly-business-review/`, was built with no Python change**:
  five sections, governed metrics in four, a demand outlook by category from the forecast
  tool, its own checks, golden, prompts and changelog. The lint, the golden eval and
  `skills list` picked it up by themselves. What building it showed:
  * The HTML page took its period only from a `month` column. A quarter has none, so the
    first quarterly page showed the run date as its heading and "vs last period" on its
    tiles. This was the one place where "a new report is only a folder" did not hold. It was
    fixed afterwards with one small, general change in `render_html.py`: the headline row
    may carry `period`, `prior_period` and `year_ago_period` text columns, and the page
    shows them as written. So the honest claim is: a new report needs no Python change
    unless it needs a new kind of page element.
  * A style file must sit in the skill's own `prompts/` folder, so the money rules are a copy
    in each skill. Sharing prompt text would need the loader to look in `_shared/prompts/`.
  * Includes do not nest, so each query includes two blocks in order
    (`_complete_through.sql`, then `_period.sql`).
* **5 Dec 2026:** the monthly review's demand outlook now shows the four categories, like the
  quarterly one. Total units added bikes and bottles, which told a business little.

### Not built
* A warning when a paused run's skill has changed on disk.
* Shared prompt text across skills.

### How to run it
```
python -m agentic_reporting.agents.report.skills list
python -m agentic_reporting.agents.report.skills show monthly-business-review
python -m agentic_reporting.agents.report.skills show quarterly-business-review
python -m agentic_reporting.agents.report.run --skill monthly-business-review --provider fake \
    [--forecast-store forecasting/out/forecast_store.sqlite]
pytest -q tests/agents/report/test_skills.py tests/agents/report/test_skill_lint.py
python -m eval.report_eval --fake
```

</details>
