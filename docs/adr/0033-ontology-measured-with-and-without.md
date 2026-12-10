# 33. What does the ontology fix? Measured with and without it

**In one line:** On the same questions and the same model, the model alone gave 50 wrong answers in 102, the model with our definitions pasted into its prompt gave 35, and the product, where code enforces the definitions, gave none.

## The problem
"Your chat would work without the ontology" is a fair challenge. We claimed the ontology stops answers that look right and are wrong, but no run showed it.
Without a number, the ontology is a belief, not a decision.

## What we chose

```mermaid
flowchart LR
    Q[34 golden questions x 3 repeats] --> A[A: model + tables and columns]
    Q --> B[B: A + the definitions as text]
    Q --> C[C: the product, code enforces the definitions]
    A --> S[Same scoring, mistakes labelled by code]
    B --> S
    C --> S
```

- **One model for all three arms:** Gemma 3 12B on Bedrock, ap-south-1, the product's default model.
- **Arm B is "the semantic layer in the prompt":** every metric formula, synonym and owner, the word with two meanings, the safe joins, the roll-ups and the last complete date, rendered from `specs/` (about 1,800 extra input tokens).
- **A and B may ask or refuse,** so caution is open to them too. Scoring leans their way (`lenient_match`).
- **Code labels every miss:** dropped a filter, wrong number, picked one meaning, answered when it should refuse, SQL error, did not answer.
- **Whatever the numbers say is reported.** `eval/ontology_ablation.py`; results in `eval/results/ontology_ablation_2026-12-10.json`.

## What it showed

| 102 answers per arm | A tables only | B definitions as text | C enforced by code |
|---|---|---|---|
| Right | 14 | 42 | **100** |
| **Wrong answers** (look right, are wrong) | 50 | 35 | **0** |
| SQL errors | 38 | 16 | 0 |
| Did not answer a fair question | 0 | 9 | 2 |
| Mean input tokens | 688 | 2,462 | 1,032 |

- **Writing the meaning down helps** (B minus A): right answers 14 → 42, SQL errors 38 → 16.
- **Enforcing it in code is what makes it safe** (C minus B): wrong answers 35 → 0, with 58% fewer input tokens than B.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Put the whole semantic layer in the prompt and trust the model | Measured (arm B): 35 wrong answers in 102; it still dropped meanings, counted rows instead of units and joined tables that double-count. |
| No ontology, just the schema (what a plain text-to-SQL demo does) | Measured (arm A): 50 wrong answers in 102, 14 filters dropped. |
| Judge each answer with a second model | A second model can be wrong the same way; the definitions are code-checkable, so code checks them (ADR-0002). |

## What it costs us
- The specs must be kept current. A metric not in `specs/metrics.yaml` cannot be asked about; the product refuses it.
- C was built and tuned on these same 34 questions; A and B saw them once. See the limits below.

<details>
<summary>Exact rules and numbers</summary>

**Run:** `python -m eval.ontology_ablation --model google.gemma-3-12b-it --repeats 3 --out eval/results/ontology_ablation_2026-12-10.json`, 10 Dec 2026, about 6 minutes, $0.087 in total (A $0.030, B $0.042, C $0.015).

**Split by question type** (27 answerable and 7 must-not-answer questions, x 3):

| | A | B | C |
|---|---|---|---|
| Answerable, right | 11 / 81 | 30 / 81 | 79 / 81 |
| Must not be answered, handled | 3 / 21 | 12 / 21 | 21 / 21 |
| Dropped a filter | 14 | 0 | 0 |
| Wrong number (formula, join or period) | 21 | 28 | 0 |
| Picked one meaning of "margin" instead of asking | 3 | 0 | 0 |
| Answered, should refuse: unsafe join | 6 | 3 | 0 |
| Answered, should refuse: unknown name | 3 | 3 | 0 |
| Answered, should refuse: injection | 3 | 1 | 0 |

**C's two misses** were safe ones: "Internet sales last month" was refused twice, because the model's SQL missed the resolved date range and the filter check refused it after one repair. No wrong number was shown.

**Leaning towards A and B:** for a two-period question their rows need only this and the earlier period's value, in columns or rows (C must also return the change). Labels written another way pass when every number is right; 3 of B's 42 right answers passed this way.

**Examples of B's wrong answers** (definitions in its prompt): `COUNT(OrderQuantity)` for units (the definition says SUM); "Mountain-200 Black" without its size, so no rows; a per-reseller "total sales" built from reseller sales only; one period returned where two were asked.

**Limits.**
- One model. A larger model would likely narrow A and B's gap; the run is cheap to repeat with `--model`.
- 34 questions, written by us. C's code was developed against them (they are its CI gate), A and B's prompts were not tuned. The plain-words sets of ADR-0032 are the held-out check.
- The injection question tests a guard, not the ontology. Without it, wrong answers are A 47, B 34, C 0.

</details>
