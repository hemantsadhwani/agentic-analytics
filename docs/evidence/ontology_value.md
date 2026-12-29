# Evidence: what the ontology fixes (10 Dec 2026)

Decision: [ADR-0033](../adr/0033-ontology-measured-with-and-without.md).
Script: [`eval/ontology_ablation.py`](../../eval/ontology_ablation.py) (offline test:
`tests/eval/test_ontology_ablation.py`). Raw results, prompts included:
[`eval/results/ontology_ablation_2026-12-10.json`](../../eval/results/ontology_ablation_2026-12-10.json).

## The command

```
AWS_PROFILE=agentic python -m eval.ontology_ablation --model google.gemma-3-12b-it \
    --repeats 3 --out eval/results/ontology_ablation_2026-12-10.json
```

Gemma 3 12B on Bedrock, ap-south-1. 34 golden questions
(`eval/datasets/golden/chat_questions_adventureworks.json`) x 3 repeats = 102 answers per arm.
About 6 minutes, $0.087.

## The result

```
                              A tables only   B definitions as text   C enforced by code
right                                    14                      42                  100
dropped a filter                         14                       0                    0
wrong number                             21                      28                    0
picked one meaning                        3                       0                    0
answered, should refuse                  12                       7                    0
SQL error                                38                      16                    0
did not answer                            0                       9                    2
wrong answers                            50                      35                    0
mean input tokens                       688                    2462                 1032
cost_usd                            0.02986                 0.04221              0.01513
A: answered, should refuse -> unsafe join 6, unknown name 3, injection 3
B: answered, should refuse -> unsafe join 3, unknown name 3, injection 1
```

## What each arm is

- **A:** every table and column of the database, and its last date. Nothing about meaning.
- **B:** A plus `definitions_text()`: the specs rendered as text (metrics with formula, synonyms,
  owner, unit; one column per grouping word; "margin" and its question; the only safe joins;
  the roll-ups; the last complete date, 2013-11-29).
- **C:** `agentic_reporting.agents.sales_chat.chat.ask`, as deployed: code picks the metric, resolves names to exact
  filters, anchors dates, refuses unsafe joins, checks the SQL keeps every filter and date.

## How to read it

- B minus A, the value of writing the meaning down: right 14 → 42, SQL errors 38 → 16.
- C minus B, the value of enforcing it in code: wrong answers 35 → 0.
- C's 2 misses are refusals (the model's SQL missed the date range; code refused it), not wrong numbers.

## Limits

One model; 34 questions written by us, which C's code was developed against; A and B's prompts
were not tuned. Scoring leans towards A and B (see the ADR). The injection question tests a
guard: without it, wrong answers are A 47, B 34, C 0.
