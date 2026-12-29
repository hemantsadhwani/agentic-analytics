---
name: investigate-a-change
kind: playbook
description: Explain why one governed metric changed between two periods. A planner splits the question into tasks for four specialist agents (sales analyst, forecast check, documents, relationships) that run at the same time; code computes and checks every number; a checked summary says what changed, where, what was recorded at the same time and whether the forecast expected it. It never states a cause.
owner: analytics-team
schedule: on demand, a "why did it change" question in chat (AG-UI routes only)
audience: anyone who asks the chat assistant
---

# Investigate a change (playbook)

This file is for people and for the skill catalog. **It never reaches a model.**
This is a *playbook* skill, not a report skill: it has no `report.yaml`, no SQL and no golden
report. The code in `agentic_reporting/agents/investigation/` runs it (ADR-0035).

## When it applies

A chat question that asks why a governed metric changed, with a period:
"Why did total sales fall in December 2013?", "What drove reseller sales in Q1 2013?".
A code rule decides (`agents/investigation/gate.py`), no model:

- a why-phrase ("why", "what caused", "what drove", "what explains", "reason for", "how come")
  and a governed metric;
- not a forecast question (those keep the forecast route);
- the investigator is switched on (`INVESTIGATE_ENABLED=1`) and the request came through a
  streaming route.

It does **not** answer, and says so with options instead:

- a target or quota question (the data holds no targets);
- an ambiguous metric ("margin": dollars or percent?);
- no period, or a period outside the data.

## The steps

1. **Scope, by code.** The metric, the filters and the two periods come from the product's own
   resolvers. The data's completeness is checked: a period that runs past one source's data
   is not like for like, and that note leads the answer.
2. **Code first** (`planner` in `rules.yaml`, mode `when_needed`). Code measures every split
   the scope allows, one SQL query for each, and runs the forecast check and the document
   search. The page shows the standard splits, and each other split where one part **stands
   out**: it holds at least half of the change and leads the next part by a quarter of it. If
   a part stands out, code runs round 2 too. If none does, or the metric is a percent, the
   planner plans round 2 (step 5). The plan says which, in one line. Modes `always` and
   `never` put the planner on every question, or on none.
   **In mode `always`, a model plans on top of a minimum by code.** **Round 1's minimum** (`round1_minimum`
   in `agents.yaml`): in every plan (the planner's, a repaired one or the standard plan) code
   adds a sales task of its own that runs the standard splits, the first three standard cuts
   the scope allows (channel, product category, sales territory group for a total; the next
   ones when a cut cannot split the scope), with no model call; the plan marks it "added by
   the playbook rule". It is one of the round's 6 tasks, so the planner reads the question,
   the scope and the catalogue of agents (`agents.yaml`) and returns up to 5 more, each one
   agent and one ask. Code validates the plan, repairs once, else runs the standard plan in
   `agents.yaml`.
3. **Specialists, at the same time.** Sales analyst (the model adds cuts to the standard
   splits, told which ones code measures already, and picks drill-downs into the biggest
   movers of all round-1 cuts, from a typed list; code compiles and runs the SQL; nothing is
   measured twice; a slow or failed model call never loses the standard splits), forecast
   check (a tool call, no model), documents (promotions and data notes, cited), relationships
   (the knowledge graph).
4. **Check, by code.** Every finding against its own rows: parts add up to the total, shares
   recomputed, a forecast verdict recomputed. A failed pick gets one retry with the problem
   quoted.
5. **One more round, if useful.** The planner reads the finding lines (never document text)
   and may add up to 4 tasks: drill into the biggest mover, search documents for its name,
   list what belongs to it. **Playbook minimum, enforced by code** (`round2_minimum` in
   `agents.yaml`): when the model's round 2 lacks them and the cap leaves room, code adds a
   document search on the top movers' names and, when the knowledge graph is set up, "what
   belongs to" the biggest mover the graph can expand (a product category, subcategory, sales
   territory group or country; names only, no numbers). A promotion that ran at the same
   time is tested, not just listed: the mover is split by promotion type (inside it; a preset
   cut, no model call) when the documents agent found an eligible promotion. The plan marks
   each such task "added by the playbook rule". The follow-up cap is 4, so these minimums
   never displace the model's own task.
6. **Answer.** The answer opens with code's headline (both values, the change, the percent).
   Code writes the lines. A model writes a summary of at most 3 sentences from
   those lines; the number checker and the cause-word rule check it; one repair; else the
   answer is the code lines. After it passes, code drops any model sentence that only repeats
   the headline (no number but the headline's, no part named); if none is left, the code
   lines follow the headline. When the actual can be compared with the forecast band (inside
   or outside), code's forecast line closes every answer, said once: the model is told code
   adds it, and code drops any model sentence about the forecast or its band. The
   code-written answer is the data-gap lead, the headline,
   then one line per kind of evidence: the first "By" line (the biggest movers), the
   forecast verdict when it is comparable ("outside the 80% band the forecast expected"),
   and what was recorded ("At the same time, 2 promotions ran (...)" or the data note).
   The band's level comes from the forecasting contract (p10 to p90: 80%), is a fact of the
   lines, and a summary may name only that level.

## The files

| File | Read by | What it holds |
|---|---|---|
| `SKILL.md` | people, the catalog | this page |
| `agents.yaml` | code; the catalogue lines go into the planner prompts | the four agents (label, what each finds, when to use it, when not), the standard plan, the standard cuts, the round-1 minimum, the standard follow-up, the round-2 minimum |
| `rules.yaml` | code only | the caps, when the planner is asked, the per-agent task limits, the forbidden cause words, the data-gap threshold |
| `prompts/planner.md` | the planner model | how to split the question |
| `prompts/follow_up.md` | the planner model | when to add a second round |
| `prompts/cuts.md` | the sales analyst's model | how to pick cuts |
| `prompts/drills.md` | the sales analyst's model | how to pick drill-downs |
| `prompts/writer.md` | the writer model | how to write the summary |
| `CHANGELOG.md` | people | one line per change |

## Rules

- No model writes SQL, a metric, a filter, a date or a number. Models pick from typed lists
  and write words that code checks.
- No ask states a cause either (the plan is shown): a model ask with a cause word gets one
  repair, then the catalogue's standard ask for that agent, noted "ask reworded by the
  playbook rule".
- The answer never states a cause. It may say "accounts for", "at the same time",
  "coincided with". The cause words are in `rules.yaml`; the checker reads them from there.
- Nothing is measured twice: a cut (dimension, inside which member) that already ran is not run
  again; the next valid pick is used, and a round-2 sales task with nothing new is marked
  skipped ("Already measured in round 1."). The same for a relationships question. Document
  searches may overlap. A round-2 ask that repeats a round-1 ask word for word is repaired.
- A part found by splitting inside a mover is stated as a share of THAT mover's change, and
  the line names the base ("79.5% of Reseller's fall"); the share of the whole change is not
  offered for it. A sentence about inside a mover carries only shares of that mover's change
  (code checks it). A percent metric has no shares at all.
- A promotion counts only when it began or ended within the two periods and overlaps one of
  them (code, from the warehouse row's dates).
- Never put a number rule in a prompt. A rule is code or YAML that code reads.

## How to change it safely

1. Change one file. Run `pytest -q tests/agents/investigation/test_investigate_playbook.py tests/agents/report/test_skill_lint.py`.
2. Run the offline investigation tests: `pytest -q tests/agents/investigation/test_investigate_*.py`.
3. Add one line to `CHANGELOG.md`.
