# Plan: the planner runs only when it is needed

**Size:** risky (it changes a live, public behaviour: how an investigation is planned)
**Date:** 2026-12-27
**Status:** built with a changed rule, approved by the owner on 27 Dec 2026, after step 2 showed the planned one cannot work (see the record). Not deployed: step 7 is open.

## Goal
A standard "why did it change?" question is answered by the fixed plan, with no planning call to a model. The planner runs only when the fixed plan's own result does not locate the change. A new set of harder questions proves both halves.

## Why
ADR-0035 measured it. On the 16 development questions the fixed plan was right in 48 of 48 answers, the same as the product, with 4.0 model calls against 9.8, $0.0019 against $0.0084 for each answer, and 3.4 s against 7.7 s typical time. So today the planner is paid for on every question and has shown no gain on any. ADR-0045 sets the rule this plan applies: the simplest pattern that passes, and a step up only on a measurement.

The money saved is small: at most $0.39 a day at the cap of 60 investigations. The real gains are time, and fewer model calls that can fail. The one wrong number in 144 answers came from a model call that passed its 15 seconds.

## Assumptions
- AdventureWorks holds changes whose driver lies off the first three standard splits (channel, product category, sales territory group). If the search finds fewer than six, the plan stops at step 2 and says so.
- This replaces the decision of 16 Dec 2026 ("the planner stays; the fixed plan is not made the default"). Hemant asked for it on 27 Dec 2026.
- The planner model, the caps, the checker and the writer do not change.
- The resume says the product has a planner. That stays true only while the planner is live for some questions (see step 2).

## Changes
| File | What changes |
|---|---|
| `eval/datasets/golden/make_investigate_golden.py`, `investigate_questions_adventureworks.json` | Harder questions, found and labelled by SQL: 8 for development, 8 held out |
| `eval/investigate_eval.py` | A fifth arm, E: the product with the planner only when needed |
| `agentic_reporting/investigate/planner.py` | A code rule that says whether round 1 located the change; round 1 follows the planner mode |
| `agentic_reporting/investigate/graph.py` | Round 2 goes to the planner only when round 1 did not locate the change |
| `skills/investigate-a-change/rules.yaml`, `investigate/playbook.py` | The planner mode (`when_needed`, `always`, `never`) and the rule's one threshold |
| `infra/modules/app/investigate.tf` | A variable for the planner mode, so a rollback is one variable |
| `web/src/screens/investigate/` | The run board says why the planner did or did not run |
| `tests/test_investigate_planner.py`, `test_investigate_graph.py`, `test_investigate_eval.py` | Tests for the rule and the three modes, written first |
| `docs/adr/0035-...md`, `0045-...md`, `docs/runbooks/investigations.md`, `docs/evidence/multi_agent_value.md` | The new measurement and the new rule |

## Reuse
- `planner.movers` already ranks each checked part by its share of the whole change. The rule reads that.
- `planner.standard_plan`, `round1_minimum` and `standard_follow_up` are the fixed plan. Nothing new is written for it.
- `eval.investigate_eval.StandardOnly` already runs the product with every planning call refused (arm D).

## Steps
1. **Write the harder questions.** A SQL search finds periods where one member of an off-standard split (colour, model, country, promotion type) carries most of the change. Code labels them, as for the first set. **Check:** `python -m eval.datasets.golden.make_investigate_golden --check` and the offline eval pass. Cost $0.
2. **Measure before building.** Run the product and the fixed plan on the 8 harder development questions, three times each. **Check:** the result file in `eval/results/`. Cost about $0.30.
   - **If the fixed plan is as good here too:** stop and ask Hemant. The planner would then be unproven on every question we can write, and switching it off changes a resume line.
   - **If the product is better:** go on to step 3.
3. **Write the rule, tests first.** After round 1 is checked, code decides "located" or "not located" from the movers. The threshold is set on the development questions only and fixed before any held-out run. **Check:** `pytest tests/test_investigate_planner.py`.
4. **Wire the three modes.** `when_needed`: round 1 is the fixed plan; round 2 is the planner's only when the change is not located. `always` is today's behaviour. `never` is the fixed plan. **Check:** `pytest tests/test_investigate_graph.py`.
5. **Show it.** The run board says one line, for example "Planner not needed: Bikes holds 82% of the fall". **Check:** the web tests.
6. **Prove it.** Arms C, D and E on all development questions, three times; then the held-out questions once, three repeats. Cost about $2. The pass rule, fixed before the run:
   - on standard questions, E is right at least as often as D, at no more than 1.5 times D's cost;
   - on harder questions, E is right at least as often as C;
   - E answers no question it should refuse.
7. **Release.** `make lint test eval`, push to `main` for dev, click every example question on dev, then the prod promote on Hemant's yes (the release-check skill).

## Proof
`python -m eval.investigate_eval --split dev --arms CDE --repeats 3`, then `--split heldout`, on real models in ap-south-1, with the result files committed. Then the three example questions on the dev site, and on prod after the promote.

## Out of scope
- The planner model, its prompts and the four specialists.
- The long investigation (ADR-0044 on its own branch).
- Chat, reports and the demand agent.

## Not now
- The pattern name on each trace, so `/ops` shows cost for each pattern.
- A learned rule in place of the one threshold.

## Rollback
Set the Terraform variable `planner_mode = "always"` and apply through the pipeline: the product plans as it does today. The kill switch `investigate_enabled` is unchanged.

---

## Record (filled in at the end)
- **What changed:** 14 harder questions (7 development, 7 held out; the search found 14, not 16), and the eval reads them. Then code first: `code_first.py`, three modes, the line on the run board, the Terraform variable, eval arm E.
- **Result of step 2:** on the 7 development questions, three times each: the product 13 of 21, the fixed plan 1 of 21. Cost $0.18.
- **Why the rule changed:** the plan's rule reads the standard splits to decide "located". In all 7 harder questions one part of a standard split holds the whole change or more, so the rule would skip the planner exactly where it helps. And code that measures every split holds the driver in all 7, in 0.1 to 0.5 s, with no model call. The owner approved that: code measures every split and shows those where one part stands out; the planner runs only when none does.
- **Result of step 6:** the pass rule held. Standard development 48 of 48 (fixed plan 48) at 1.28 times its cost; harder development 21 of 21 (planner always 13); harder held out, once, 21 of 21 (planner always 15); nothing answered that should be refused. Cost $0.44.
- **Left open:** the planner's own round has almost no test questions; the answer's words name the driver in 10 of 21 held-out answers (the tables always show it).
- **Proof:** `python -m eval.investigate_eval --split dev_hard --arms CD --repeats 3`, result in `eval/results/investigate_eval_2026-12-27_hard_dev_cd_e4a265a.json`; `tests/test_investigate_eval.py`.
