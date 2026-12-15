# Evidence: what the multi-agent investigation buys, measured (15 Dec 2026)

The measurement behind [ADR-0035](../adr/0035-multi-agent-investigations.md). The labels and the
reporting rule were written before the run: whatever the table shows is what we report.

## What ran

| Item | Value |
|---|---|
| Script | `eval/investigate_eval.py` (arm B: `eval/investigate_single_agent.py`) |
| Questions | `eval/datasets/golden/investigate_questions_adventureworks.json`: 24 "why did it change" questions, 16 development and 8 held out; 19 answerable, 4 that must not be answered, 1 that belongs to another route |
| Reference answers | Computed by SQL in `eval/datasets/golden/make_investigate_golden.py`. No model wrote a reference number |
| Models | DeepSeek V3.2 for every arm's decisions; Gemma 3 12B for the documents and graph routes; Titan embeddings. Bedrock, ap-south-1 |
| Product code | Commit `a7d58b7`. Later commits change only the web page, the docs, the eval and its tests |
| Knowledge graph | The dev graph on Neptune Analytics, read-only, in every arm |
| Forecast store | A copy of the production store; its sha256 is in the results file |
| Repeats | Development: A once, B, C and D three times. Held out: one invocation, three repeats, never re-run |
| Cost | About $1.50 for the final runs; $2.35 with the earlier and smoke runs |
| Throttling | None: 0 throttled calls counted in every answer |
| Results | `eval/results/investigate_eval_2026-12-15.json` |

## The four arms

- **A, off.** The product with investigations switched off: what a visitor got before.
- **B, one agent.** One model loop with all four tools, the same playbook text and the same caps.
- **C, the product.** Planner, four specialists in parallel, code checker, checked writer.
- **D, fixed plan.** The product with the standard plan only: no planner, no model picks, no model follow-up. The same writer.

## Development set (16 questions; 48 answers for B, C and D)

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

## Every wrong answer of the product (arm C)

| Case | What happened |
|---|---|
| i10, repeat 1 | "Why did total sales in Europe jump in Q1 2013?" The planner ran product, promotion, model and colour cuts and no channel cut, so Reseller (80% of the rise) never appeared. Labelled "missed a driver". |
| i10 repeat 2, i03 repeat 2, i07 repeat 3, i11 repeat 2 | Labelled right by the lenient rule: the driver is in a finding's table and not in the summary text. |
| h05, h08 (held out) | Not answered, in every arm. The code gate declines both; see the limits. |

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
- **What the labels do not check:** whether a share is quoted on the right base, whether a named
  promotion is the right one, and whether a driver named only in a table was clear to a reader.
- **An earlier arm A and B run** was made before the last fixes, with a 14-call cap and no graph.
  Its console log is kept in the results file under `earlier_run_before_final_code`. The tables
  above are the final run only.
- **Not covered:** an instruction planted inside a document; the question reader (off in this run);
  the HTTP stream and the daily caps (the runs call the chat core in-process); the production graph.

## Run it again

```bash
export AWS_PROFILE=agentic AWS_REGION=ap-south-1 NEPTUNE_GRAPH_ID=<graph id>
python -m eval.investigate_eval --split dev --arms A --repeats 1 --forecast-store <store> --out out.json --append
python -m eval.investigate_eval --split dev --arms BCD --repeats 3 --forecast-store <store> --out out.json --append
python -m eval.investigate_eval --fake      # offline, the CI gate
```

The harness refuses a second held-out run into the same results file.
