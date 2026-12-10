# 32. When may a fine-tuned small model read chat questions?

**In one line:** A small model, tuned on code-checked examples, reads only the questions our word matcher cannot read. Code checks every reading, and the model is used only if it beats every prompt-only option on questions it never saw.

## The problem
The chat reads a question by matching words to the governed metrics and columns. Any word it cannot explain stops the question, so "Bottom 5 products…" or "Which 3 subcategories had the lowest…" get "not understood".
A large model given the whole schema in its prompt reads only about three in four plain-words questions correctly (measured below). It invents column names, turns words into filters, and adds groupings nobody asked for.

## What we chose

```mermaid
flowchart LR
    A[Question] --> B[Word matcher, as today]
    B -- understood --> E[Code compiles SQL]
    B -- not understood --> C[Tuned reader: question to typed request]
    C --> D{Code checks every name, value, date, join}
    D -- pass --> E
    D -- fail --> F[Today's 'not understood' answer]
```

- **The model never writes SQL or dates.** It returns a short typed request: metric, group-by, filter words, time words, rank, comparison, or "ask back" / "refuse".
- **Training data is built by code** (`finetuning/reader/generate.py`): 11,376 examples, every label checked by the product's own date parser, join map and warehouse values.
- **Two students, one data set:** Nova Micro on Bedrock (managed) and Qwen3-4B with QLoRA on SageMaker (open weights, served with vLLM).
- **Gates fixed before any tuned model is scored** (G0 to G3 below). The sealed test set is run once.
- **Off by default.** The reader runs only when `READER_MODEL_ID` is set; any failure falls back to today's answer.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| A larger model with the whole schema in the prompt | Measured: 73.3% correct, 25% wrong readings, 1.5K input tokens, about 1 s per call. |
| A small model with retrieved schema lines and examples (RAG) | Measured: 71.7% correct, 23.3% wrong readings. Retrieval gives facts, not the habits (valid names, refusing, short output). |
| Tune a model to write SQL | Code already decides metric, filters, dates and joins; a SQL writer would learn what a compiler computes. |

## What it cannot do yet
- The test questions were written by Claude, not by a person (Hemant's ruling, 10 Dec). They were kept independent of the generator's templates and checked for overlap, but they are weaker evidence than a person's own words.
- Nova custom models run only in us-east-1, so a reader call sends the question text out of India (public sample data).
- The request schema has no averages; "average…" questions are refused.

## Try it
```
python -m finetuning.reader.arms --questions eval/datasets/golden/chat_plain_dev_adventureworks.json \
    --arms teacher,nova_rag --out /tmp/arms.json --max-usd 0.2
python -m finetuning.reader.gate g0 --results eval/results/reader_g0_2026-12-10.json
```

## In short
> Even a large model reads our schema wrong one time in four, and retrieval does not fix it. So a small model learns the habits from examples that code has checked, and code checks every request it returns. It ships only if it beats every prompt-only option on questions it never saw.

## New words
| Word | Meaning |
|---|---|
| fine-tuning | Training an existing model a little more on our own examples |
| QLoRA | Fine-tuning a small add-on to a model stored in 4-bit numbers, so it fits one small GPU |
| typed request | A short JSON object with fixed fields; code can check every field |
| sealed set | Test questions kept unseen until the one final run |
| teacher | The large model used as the yardstick |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

### Data
- Generator `finetuning/reader/generate.py`, seed 20261210, anchor 2014-01-28. Train 9,480 (answer 7,280, ask back 700, refuse 1,500), val 948, val_heldout 948 (held-out templates, words and 15% of values). Manifest `finetuning/data/reader/manifest.json`.
- Test questions: `eval/datasets/golden/chat_plain_dev_adventureworks.json` (60: 48 answer, 3 ask back, 9 refuse) and `chat_plain_final_adventureworks.json` (140 sealed: 112 / 7 / 21), sha256 `6dcd3b870181a9c9ff8bf0c779063d21d95c4b04785349168b3af1e6f3a9a94e`. Max word overlap with any generated question 0.67, median 0.42.

### Scoring (`finetuning/reader/arms.py`)
- A reply is parsed by the product's `ReadRequest`. **Correct** = the same reading by meaning: same status; for answers the same metric, group-by, filters (column + phrase), rank and comparison, the time phrase resolved to the same dates by `agentic_reporting.timeframe.resolve`, and a grain that can give only one bucket counted as no grain. "Strict" (literal fields) is reported beside it.
- **Wrong** = a different reading, or an answer where a refusal was due. **Abstain** = asked back or refused when it should have answered. **Invalid** = no parsable request.

### Gates (`finetuning/reader/gate.py`)
| Gate | Rule | If it fails |
|---|---|---|
| G0 gap (dev 60) | Best untuned small arm trails the teacher by ≥ 10 points **or** gives > 2% wrong readings; today's matcher leaves ≥ 20% unread or misread. The teacher's score is reported (see the amendment) | Stop |
| G1 data | ≥ 3,000 verified answer examples; every metric × kind cell ≥ 15; zero overlap with dev or sealed | Do not train |
| G2 pilot (dev 60, 1,000 examples) | Tuned pilot beats the best untuned small arm by ≥ 5 points; **beats the teacher**; invalid output ≤ 1% | Do not promote |
| G3 promotion (sealed 140, once) | Correct ≥ teacher − 2 points; wrong ≤ 1% and ≤ teacher; ≥ best untuned small + 5 points; ≥ 90% correct refusals; p50 ≤ 0.5 × teacher; input tokens ≤ 0.3 × teacher; golden 27/27 unchanged through the dev API | Keep today's product |

**Amendment, 10 Dec 2026 (made after seeing the G0 numbers, before any tuned model was scored; Hemant's ruling).** The frozen plan had "the teacher reads ≥ 90%" in G0 as a check that the task can be learned. The teacher read 73.3%. Instead of stopping, learnability moved to G2: the tuned pilot must beat the teacher on dev. The 300-example pilot point was dropped the same day (one pilot at 1,000).

### G0 result, 10 Dec 2026 (dev 60, `eval/results/reader_g0_2026-12-10.json`)
| Arm | Model, prompt | Correct | Strict | Wrong | Invalid | Refusals right | p50 ms | p95 ms | Input tokens | Cost |
|---|---|---|---|---|---|---|---|---|---|---|
| teacher | DeepSeek V3.2, whole schema | 73.3% | 21.7% | 25.0% | 0.0% | 75% | 1,033 | 1,673 | 1,485 | $0.077 |
| nova_rag | Nova Micro, retrieved lines + 4 examples | 71.7% | 70.0% | 23.3% | 5.0% | 50% | 475 | 602 | 1,333 | $0.003 |
| nova_few | Nova Micro, schema + 8 examples | 63.3% | 55.0% | 30.0% | 6.7% | 50% | 500 | 749 | 1,879 | $0.004 |
| gemma4b_rag | Gemma 3 4B, retrieval | 46.7% | 46.7% | 48.3% | 5.0% | 42% | 309 | 587 | 1,378 | $0.004 |
| gemma4b_few | Gemma 3 4B, few-shot | 21.7% | 21.7% | 60.0% | 8.3% | 42% | 330 | 557 | 1,942 | $0.005 |
| nova_zero | Nova Micro, schema only | 5.0% | 5.0% | 73.3% | 21.7% | 25% | 576 | 752 | 1,383 | $0.004 |
| gemma4b_zero | Gemma 3 4B, schema only | 5.0% | 5.0% | 86.7% | 8.3% | 8% | 559 | 903 | 1,431 | $0.004 |

Latency is wall time from ap-south-1, one call at a time. G0 decision: PASS under the amendment (best untuned small arm gives 23.3% wrong readings).

### Training
- Nova Micro (`finetuning/reader/nova_job.py`, us-east-1): pilot 1,000 rows (proportional per kind × metric cell), full 9,480 rows; 2 epochs, learning rate 1e-5; on-demand deployment (no idle charge). Estimated $0.39 + $3.70 to train, $1.95 a month per kept model.
- QLoRA (`finetuning/reader/train_qlora.py`, `sm_job.py`, ap-south-1): Qwen/Qwen3-4B-Instruct-2507 (Apache-2.0), NF4, LoRA r = 16, spot ml.g5.xlarge; the same 1,000 pilot rows.

### Results
G2 and G3 lines are added here as they run.

</details>
