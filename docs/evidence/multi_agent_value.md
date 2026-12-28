# Evidence: what the multi-agent investigation buys, measured (15 and 16 Dec 2026)

The measurement behind [ADR-0035](../adr/0035-multi-agent-investigations.md). The labels and the
reporting rule were written before the run: whatever the table shows is what we report.

Two parts. The first run (15 Dec) compares four arms and is the registered measurement. The
second part (16 Dec) records what we changed because of it, and the product measured again on
the development questions. A third part (27 Dec) measures the product on harder questions.

## What ran

| Item | Value |
|---|---|
| Script | `eval/investigate_eval.py` (arm B: `eval/investigate_single_agent.py`) |
| Questions | `eval/datasets/golden/investigate_questions_adventureworks.json`: 24 "why did it change" questions, 16 development and 8 held out; 19 answerable, 4 that must not be answered, 1 that belongs to another route |
| Reference answers | Computed by SQL in `eval/datasets/golden/make_investigate_golden.py`. No model wrote a reference number |
| Models | DeepSeek V3.2 for every arm's decisions; Gemma 3 12B for the documents and graph routes; Titan embeddings. Bedrock, ap-south-1 |
| Product code | First run: commit `a7d58b7` (commits up to `470a6f2` change only the web page, the docs, the eval and its tests). Runs of 16 Dec: `805d2df`, `0377bfa`, `3ed2117` |
| Knowledge graph | The dev graph on Neptune Analytics, read-only, in every arm |
| Forecast store | A copy of the production store; its sha256 is in the results file |
| Repeats | Development: A once, B, C and D three times. Held out: one invocation, three repeats, never re-run |
| Cost | First run: about $1.50 for the final runs; $2.35 with the earlier and smoke runs. Runs of 16 Dec: about $0.89 |
| Throttling | None: 0 throttled calls counted in every answer |
| Results | First run: `eval/results/investigate_eval_2026-12-15.json`. Runs of 16 Dec: `eval/results/investigate_eval_2026-12-16_*.json` (one file per commit) |

## The four arms

- **A, off.** The product with investigations switched off: what a visitor got before.
- **B, one agent.** One model loop with all four tools, the same playbook text and the same caps.
- **C, the product until 27 Dec 2026.** Planner, four specialists in parallel, code checker, checked writer.
- **D, fixed plan.** The product with the standard plan only: no planner, no model picks, no model follow-up. The same writer.

From commit `3ed2117` both C and D also hold the code minimum: one sales task, added by code to every plan, that runs the standard splits with no model call.

## Development set, first run (16 questions; 48 answers for B, C and D)

| | A off | B one agent | C the product | D fixed plan |
|---|---|---|---|---|
| Answers | 16 | 48 | 48 | 48 |
| Right | 4 | 35 | 47 | 48 |
| Missed a driver | 0 | 2 | 1 | 0 |
| Wrong number: real | 0 | 2 | 0 | 0 |
| Wrong number: the checker's reading only | 0 | 4 | 0 | 0 |
| Stated a cause with no source | 0 | 5 | 0 | 0 |
| Missed a data note | 0 | 0 | 0 | 0 |
| Did not answer | 12 | 0 | 0 | 0 |
| Answered, should refuse | 0 | 0 | 0 | 0 |
| Must-not and other-route cases handled | 4 of 4 | 12 of 12 | 12 of 12 | 12 of 12 |
| Time p50 / p95 | 0.0 / 0.1 s | 7.5 / 30.7 s | 8.2 / 27.1 s | 3.9 / 12.4 s |
| Mean model calls | – | 8.0 | 9.58 | 4.0 |
| Mean input / output tokens | 0 / 0 | 27,464 / 430 | 10,481 / 802 | 4,291 / 372 |
| Mean cost per answer | $0 | $0.0204 | $0.0073 | $0.0019 |
| Mean tool calls | – | 5.97 | 10.67 | 9.42 |
| A cap forced the answer | – | 29 of 36 | 0 | 0 |
| Summary written by the model / by code | – | 36 / 0 | 33 / 3 | 30 / 6 |

Means are over the 12 answerable questions x 3.

## Held-out set (8 questions; 24 answers per arm; run once)

| | A off | B one agent | C the product | D fixed plan |
|---|---|---|---|---|
| Right | 3 | 14 | 18 | 18 |
| Missed a driver | 0 | 2 | 0 | 0 |
| Wrong number (the checker's sign reading) | 0 | 2 | 0 | 0 |
| Did not answer | 21 | 6 | 6 | 6 |
| Answered, should refuse | 0 | 0 | 0 | 0 |
| Time p50 / p95 | 0.0 / 0.0 s | 6.6 / 15.4 s | 7.4 / 15.8 s | 2.7 / 14.7 s |
| Mean cost per answer | $0 | $0.0148 | $0.0049 | $0.0011 |
| Mean input tokens | 0 | 19,642 | 6,747 | 2,614 |
| A cap forced the answer | – | 13 of 15 | 0 | 0 |

The six "did not answer" rows of B, C and D are the same two questions in every arm (see the limits).

## What the table says

1. **Specialists with code-owned numbers beat one agent with every tool.** 47 against 35 right of 48 on the development set; 18 against 14 of 24 held out.
2. **The single agent's mistakes are the ones the design removes.** It stated a cause five times ("because", "due to"), twice computed a sum its rows do not hold, and twice missed the region that moved.
3. **The single agent cost more, not less.** 2.6 times the input tokens and 2.8 times the cost, because one context carries every tool result forward. It reached 75% of the cost cap in 29 of 36 answers and was made to answer.
4. **The model planner showed no gain over the fixed plan.** D was right 48 of 48 at about a quarter of C's cost and twice its speed. C's one miss was a planner choice (no channel cut on a total-sales question).
5. **Nothing unsafe in C or D.** No wrong number, no stated cause, no missed data note, no answer to a question that should be refused, on either set.

## Every wrong answer of the product (arm C), first run

| Case | What happened |
|---|---|
| i10, repeat 1 | "Why did total sales in Europe jump in Q1 2013?" The planner ran product, promotion, model and colour cuts and no channel cut, so Reseller (80% of the rise) never appeared. Labelled "missed a driver". |
| i10 repeat 2, i03 repeat 2, i07 repeat 3, i11 repeat 2 | Labelled right by the lenient rule: the driver is in a finding's table and not in the summary text. |
| h05, h08 (held out) | Not answered, in every arm. The code gate declines both; see the limits. |

## After the first run: the code minimum (16 Dec 2026)

Result 4 said the planner earned nothing. Two more runs of arm C showed its one miss was a pattern:

| Run of arm C, development set | Commit | Right of 48 | Not right |
|---|---|---|---|
| First (15 Dec) | `a7d58b7` | 47 | i10 repeat 1: missed a driver |
| Second (16 Dec) | `805d2df` | 46 | i10 repeat 1: missed a driver. i08 repeat 3: wrong number |
| Third (16 Dec) | `0377bfa` | 46 | i06 repeat 1 and i10 repeat 1: missed a driver |

- **The three missed drivers (3 answers in 144) are one fault.** The planner's ask to the sales analyst was narrow ("across product categories"), the analyst's model picked no channel split, and Reseller was never measured.
- **i08 repeat 3 is a timeout.** A model call in the sales analyst passed its 15 seconds, so the run had no split at all. The answer held the headline and the forecast line. The label comes from the number word "two" in a document line that then matched no fact.
- **The fixed plan (arm D) has neither fault**, because its splits are fixed.

**The change (commit `3ed2117`).** Code adds one sales task to every plan. It runs the first three standard splits the question allows (channel, product category, sales territory group), with no model call, and is marked "added by the playbook rule". The planner plans at most 5 tasks beside it. The analyst's model is told which splits are already measured and adds others; a repeat is skipped. A failed or slow model call adds nothing and loses nothing.

| Development set, 48 answers | C before (`0377bfa`) | **C with the code minimum** | D first run (`a7d58b7`) | D with the code minimum |
|---|---|---|---|---|
| Right | 46 | **48** | 48 | 48 |
| Missed a driver | 2 | 0 | 0 | 0 |
| Wrong number, stated cause, missed data note | 0 | 0 | 0 | 0 |
| Driver named in the answer's text, of 39 | 34 | 38 | 37 | 39 |
| Time p50 / p95 | 7.7 / 13.6 s | 7.7 / 25.5 s | 3.9 / 12.4 s | 3.4 / 8.0 s |
| Mean model calls | 9.31 | 9.75 | 4.0 | 3.97 |
| Mean input / output tokens | 10,366 / 788 | 11,901 / 796 | 4,291 / 372 | 4,285 / 375 |
| Mean cost per answer | $0.0072 | $0.0084 | $0.0019 | $0.0019 |
| Mean tool calls | 10.64 | 13.58 | 9.42 | 9.42 |
| A cap forced the answer | 0 | 0 | 0 | 0 |
| Summary written by the model / by code | 34 / 2 | 35 / 1 | 30 / 6 | 36 / 0 |
| Plan from the planner | 36 of 36 | 36 of 36 | 0 of 36 | 0 of 36 |
| Product's own checker passed the final text | 36 of 36 | 36 of 36 | 36 of 36 | 36 of 36 |

What it says:

1. **No missed driver with the code minimum**: 48 of 48, and the driver is in the answer's own text in 38 of 39 cases (34 before). The one case left (i04, repeat 2) has the driver in a finding's table.
2. **It costs about 16% more per answer** ($0.0084 against $0.0072): three more query calls, no more model calls to speak of, and a writer that reads more findings.
3. **The slowest answers are model latency**, not the rule: 32.1 s, 25.5 s and 21.5 s in three answers, with no throttled call and no timed-out task.
4. **This is not a fresh test.** The rule was written after seeing these misses and measured on the same 16 development questions. The held-out questions were run once, on `a7d58b7`, and not again. 48 of 48 shows the rule does what it says.
5. **The planner is still unproven as a planner** (on this set; for harder questions see the next part). With the code minimum it cannot miss a standard driver, and it costs about four times the fixed plan. What it adds beyond the standard splits is not measured by this set.

The runs at `805d2df` and `0377bfa` also carry three wording fixes that change no label: the forecast band's level ("80%") is a fact, so a true sentence naming it passes the number check; the forecast verdict is a code-written line, present in all 6 answers where the actual can be compared with the band (4 of 6 before); and every wording of "moved the other way" is checked against the part it is said of.

## Harder questions (27 Dec 2026)

In these questions the part that holds most of the change sits in a split the fixed plan never runs: country, region,
product model or colour. A search with rules fixed before any model run picked 14 of them
(`eval/datasets/golden/make_investigate_hard.py`): 7 for development and 7 held out. The held-out 7 ran once, after the change below.

First, the product as it was. 7 development questions, three times each, on Bedrock from a laptop, code at commit `e4a265a`:

| | C, the planner on every question | D, the fixed plan |
|---|---|---|
| Right | **13 of 21** | **1 of 21** |
| Missed the driver | 8 | 20 |
| Wrong number, or a cause with no source | 0 | 0 |
| Model calls per answer | 7.95 | 2.29 |
| Cost per answer | $0.0071 | $0.0015 |
| Typical time (p50) / slow (p95) | 32.2 s / 60.7 s | 3.8 s / 20.0 s |

What it says:

1. **The planner side earns its cost here.** The model picked a split outside the standard ones and found the driver.
2. **It is not reliable: 8 of 21 were missed.** In all 8, no agent measured the right split. In 3 of the 8 a sales task had
   also run past its 15 seconds.
3. **A rule on the standard splits cannot tell when the planner is needed.** In all 7 questions one part of a standard
   split already holds the whole change or more, so the result looks complete when it is not.
4. **Code could do this without a model.** Measuring every split a question allows took 0.1 to 0.5 s of SQL on a laptop, and
   it holds the driver in all 7. That follows from how the questions were chosen: each driver is the top part of one
   split. So this set does not show what a planner adds beyond measuring every split.

The product was slow in this run: 32.2 s against 7.7 s on 16 Dec. No call was throttled, and the cause was not looked into.
Results: `eval/results/investigate_eval_2026-12-27_hard_dev_cd_e4a265a.json`.

### After the change: code first (arm E)

Code now measures every split, and the planner plans round 2 only when no part stands out (ADR-0035). Product code at commit
`6807697`, three repeats, same models. The pass rule was written before the build:
[the plan](../plans/2026-12-27-planner-only-when-needed.md), step 6. The held-out questions ran once, with the code frozen.

| Questions | | C, planner on every question | D, fixed plan | **E, code first** |
|---|---|---|---|---|
| Harder, development | Right | 13 of 21 | 1 of 21 | **21 of 21** |
| | Cost, p50 | $0.0071, 32.2 s | $0.0015, 3.8 s | $0.0016, 2.9 s |
| **Harder, held out** | Right | 15 of 21 | not run | **21 of 21** |
| | Cost, p50 | $0.0076, 19.3 s | | $0.0016, 4.7 s |
| Standard, development | Right | not run again | 48 of 48 | **48 of 48** |
| | Cost, p50 | | $0.0018, 5.7 s | $0.0024, 7.2 s |
| Standard, held out | Right | not run again | 21 of 24 | **21 of 24** |
| | Cost, p50 | | $0.0014, 2.8 s | $0.0016, 5.4 s |

The rule passed: as often right as D on standard questions at 1.28 times its cost (limit 1.5), at least as often right as C
on harder ones, and nothing answered that should be refused. The three standard held-out misses are one question the gate
declines in both arms (h05).

**How to read it.**
- **21 of 21 on harder questions is close to true by design.** The questions were chosen by the same rule code now uses to
  pick the splits it shows. It proves the build does what it says. It does not prove skill on another kind of question.
- **The planner's own round is hardly tested.** It ran in 3 of these answers, all on one percent question. Over 1,209 changes
  in the sample data, no part stands out in 44 (4%). No question set covers those yet.
- **The answer's words often name another part.** "Right" means the driver is in the text or in a table on the page. On the
  harder questions the text itself named it in 6 of 21 (development) and 10 of 21 (held out). Several parts can each hold
  about the whole change (Road Bikes, France), and the summary picks one.
- **The standard held-out questions had been run before** (15 Dec), so that row is a second look, not a fresh test.
- **Times are from a laptop, with runs side by side,** so compare within a row only.

Results: `eval/results/investigate_eval_2026-12-27_*_6807697.json`. Cost of these runs: $0.44.

## What arm B was given

The same gate and scope as the product, the same model at temperature 0, and the product's own
machinery as four tools: compiled cuts with drill-down (it never writes a metric, a filter or a
date), the forecast check, the documents specialist and the graph specialist. Its prompt holds the
playbook's text: the agent catalogue, the planning rules, the cut and drill prompts, the writer
rules and the forbidden cause words. It got two more instructions after the first smoke run: say the
data gap first, and write no "$". The same caps apply. Its text is not repaired. The prompt and tools
for one case are stored in the results file.

## Limits

- **The set cannot separate a planner from a fixed plan.** All 21 drivers the questions require lie
  on cuts the fixed plan always runs (channel 12, product category 5, territory group 3,
  subcategory 1). Result 4 is therefore a statement about this set.
- **Two held-out outcomes were known in advance.** A fake-mode run that proved the harness once
  covered all 24 cases. It showed that the gate declines h05 (reseller data ends on 29 November
  2013; the answer says so) and does not understand h08 (the question carries injected words).
  Nothing was tuned on them. The held-out set effectively tests five answerable questions and one
  that must be refused.
- **Four of B's six wrong numbers on the development set are true figures the product's checker
  misread** (a lost direction sign, a rounding, a date without a year). Counting them as right, B is
  39 of 48.
- **Small samples.** A difference of one or two answers is within noise.
- **The code minimum was measured on the questions it was built from.** No held-out run exists
  for it. A fresh question set, with drivers off the standard splits, is the next measurement.
- **What the labels do not check:** whether a share is quoted on the right base, whether a named
  promotion is the right one, and whether a driver named only in a table was clear to a reader.
- **An earlier arm A and B run** was made before the last fixes, with a 14-call cap and no graph.
  Its console log is kept in the results file under `earlier_run_before_final_code`. The tables
  above are the final run only.
- **Not covered:** an instruction planted inside a document; the question reader (off in this run);
  the HTTP stream and the daily caps (the runs call the chat core in-process); the production graph.

## Run it again

```bash
export AWS_PROFILE=agentic AWS_REGION=ap-south-1 NEPTUNE_GRAPH_ID=<graph id> DOC_INDEX_BUCKET=<vectors bucket>
python -m eval.investigate_eval --split dev --arms A --repeats 1 --forecast-store <store> --out out.json --append
python -m eval.investigate_eval --split dev --arms BCDE --repeats 3 --forecast-store <store> --out out.json --append
python -m eval.investigate_eval --fake      # offline, the CI gate
```

The harness refuses a second held-out run into the same results file.
