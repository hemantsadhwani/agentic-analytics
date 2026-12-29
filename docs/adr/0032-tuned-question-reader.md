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
- A reply is parsed by the product's `ReadRequest`. **Correct** = the same reading by meaning: same status; for answers the same metric, group-by, filters (column + phrase), rank and comparison, the time phrase resolved to the same dates by `agentic_reporting.agents.sales_chat.timeframe.resolve`, and a grain that can give only one bucket counted as no grain. "Strict" (literal fields) is reported beside it.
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
- QLoRA (`finetuning/reader/train_qlora.py`, `sm_job.py`): Qwen/Qwen3-4B-Instruct-2507 (Apache-2.0), NF4, LoRA r = 16, on-demand ml.g5.xlarge in us-east-1 (ap-south-1 had no g5 training capacity on 10 Dec); pilot (the same 1,000 rows), full (9,480, $1.57) and a reworded run like `nova_tuned_rw`.

### Results on dev (60 questions, `eval/results/reader_dev_2026-12-10.json`)
| Arm | Training | Correct | Wrong | Invalid | Refusals right | p50 ms | Input tokens | Correct and passes checks (of 48 answerable) | Wrong and passes checks | Refusal questions answered |
|---|---|---|---|---|---|---|---|---|---|---|
| teacher | none (DeepSeek V3.2, whole schema) | 73.3% | 25.0% | 0.0% | 75% | 1,033 | 1,485 | 4 | 1 (1.7%) | 0 |
| nova_rag | none (best untuned small) | 71.7% | 23.3% | 5.0% | 50% | 475 | 1,333 | 35 | 0 | 1 |
| nova_tuned_pilot | 1,000 template rows, short prompt | 33.3% | 53.3% | 11.7% | 58% | 890 | 85 | n/a | n/a | n/a |
| nova_tuned_full | 9,480 template rows, short prompt | 58.3% | 38.3% | 3.3% | 67% | 899 | 85 | 26 | 1 (1.7%) | 1 |
| nova_tuned_rw | 9,480 rows, 6,250 reworded, names prompt | **83.3%** | 11.7% | 5.0% | 83% | 842 | 321 | **39** | 0 | 1 |

The last three columns run the product's own checks (`reader.check_request`) on each reply, as
`gate.after_checks` does: a reading that fails a check falls back to today's answer, so it is neither
used nor wrong. "Correct" is scored by meaning (time phrases resolved to dates); the checks need the
filter and time words copied exactly, which the tuned models learned and the teacher mostly did not
(31 of its 35 correct readings paraphrase a phrase and are refused, so in the product they fall back).

**G2 (pilot) FAILED** on the template data: the tuned pilot read 33.3%. Validation loss had fallen to 0.006,
so loss said nothing about accuracy. Two causes, both fixed in the data, not the gate:
1. **Template wording.** The generator's questions are shaped by templates; plain-English questions broke
   the model (it read "bought online" as a filter instead of the internet metric). Fix: the rewording pass
   (`finetuning/reader/reword.py`, plan phase 5): DeepSeek V3.2 rewrites each train question; code keeps a
   rewrite only if the same label still passes `verify.check`, the metric's channel and measure words
   survive, and every breakdown column is still named. 8,780 sent, 6,250 kept, $0.54; 9 rewrites too close
   to a dev or sealed question were put back to the original wording.
2. **Memorised names.** The short prompt lists no names, so the model invented columns. Fix: every metric
   and table.column name in compact form after the instruction (`read_request.READER_PROMPT`, about 320
   tokens, the same text in training and in the product).
A retrain on the template data with the names prompt alone was started and stopped (it could not fix the
wording). The reworded run (`nova_tuned_rw`) is the promotion candidate.

**Amendment 2, 10 Dec 2026 (G3; made after seeing the dev numbers above, BEFORE the sealed set was run;
Hemant's ruling "amend openly, then run").** On dev, four frozen G3 rules fail for every model including
the teacher on raw output: wrong ≤ 1% (teacher 25%), refusals ≥ 90%, p50 ≤ 0.5 × teacher (the custom
model is served only in us-east-1, so every call crosses from Mumbai), invalid ≤ 1%. In the product a
reading is used only if it passes the code checks; anything else falls back to today's answer. G3 is
therefore judged as users see it (`gate.g3_amended`; the frozen rules are still printed as INFO):

| Rule (amended) | Was |
|---|---|
| Correct ≥ teacher − 2 points | unchanged |
| Wrong **after the product's checks** ≤ 2% and ≤ the teacher's after-check rate | raw wrong ≤ 1% and ≤ teacher |
| ≥ best untuned small + 5 points | unchanged |
| Refusal and ask-back questions answered after the checks ≤ 2% of all questions | ≥ 90% raw correct refusals |
| p50 ≤ the teacher's p50 | p50 ≤ 0.5 × teacher |
| Input tokens ≤ 0.3 × teacher | unchanged |
| Golden 27/27 through the dev API | unchanged |

Invalid output is no longer a separate G3 rule: it falls back, like a failed check. On dev the candidate
passes the amended G3 (83.3% vs teacher 73.3% and nova_rag 71.7%; 0.0% wrong after checks; 1.7% refusal
questions answered; 39 of 48 answerable questions correct and passing the checks; 842 ms vs 1,033 ms; 321 vs 1,485 tokens).

### G3, sealed 140 (run once, 10 Dec 2026, `eval/results/reader_g3_sealed_2026-12-10.json`)
| Arm | Correct | Wrong | Invalid | Refusals right | p50 ms | Input tokens | Cost |
|---|---|---|---|---|---|---|---|
| teacher | 72.9% | 25.0% | 0.7% | 75% | 1,027 | 1,485 | $0.180 |
| nova_rag | 55.0% | 27.1% | 17.1% | 46% | 494 | 1,338 | $0.008 |
| nova_few | 54.3% | 35.0% | 10.0% | 54% | 491 | 1,879 | $0.010 |
| nova_tuned_rw | **78.6%** | 13.6% | 7.9% | 79% | 836 | 321 | $0.003 |

Amended G3 for `nova_tuned_rw`: correct vs teacher PASS (78.6% vs 72.9%); beats the best untuned small
arm PASS (+23.6 points); p50 PASS; input tokens PASS. **Wrong after the product's checks FAIL** (2.9%,
4 of 140, against ≤ 2% and the teacher's 0.7%). **Refusal questions answered after the checks FAIL**
(3.6%, 5 of 140, against ≤ 2%). **Decision: FAIL. The reader stays off; the product keeps today's path.**
The rules were not changed after this run. The sealed set is now spent: any further attempt needs a
new sealed set, written fresh and run once.

### Product change before a fresh sealed set (10 Dec 2026)
Two code checks were added to `reader.check_request` (`agentic_reporting/agents/sales_chat/metric_words.py`), tested on dev only:
the question's own words must name the chosen metric (channel and measure), and clear refusal words
(averages, personal data, stock, write requests) block a reading. Like every check, they only refuse; a refused
reading falls back to today's answer. The rewording pass uses the same word rule. On dev the tuned model kept
39 of 48 correct readings passing, with 0 wrong and 0 refusal questions answered after the checks.
The G3 rules were not changed.

### G3, fresh sealed 140 (run once, 10 Dec 2026, `eval/results/reader_g3_final2_2026-12-10.json`)
Set: `chat_plain_final2_adventureworks.json` (112 answer, 7 ask-back, 21 refuse; sha256 `9abb079a…`; word
overlap with training, dev and the spent sealed set at most 0.67). Written without calling any model.

| Arm | Correct | Wrong | Invalid | Refusals right | p50 ms | Input tokens | Cost |
|---|---|---|---|---|---|---|---|
| teacher | 71.4% | 27.9% | 0.0% | 68% | 1,078 | 1,485 | $0.180 |
| nova_rag | 60.7% | 28.6% | 10.7% | 43% | 479 | 1,347 | $0.008 |
| nova_few | 57.1% | 32.1% | 10.7% | 54% | 489 | 1,879 | $0.010 |
| nova_tuned_rw | **76.4%** | 10.7% | 12.9% | 86% | 841 | 321 | $0.003 |

Amended G3 for `nova_tuned_rw`: correct vs teacher PASS (76.4% vs 71.4%); **wrong after the product's checks
PASS (0.7%, 1 of 140; teacher 0.7%)**; beats the best untuned small arm PASS (+15.7 points); **refusal questions
answered after the checks PASS (0.7%)**; p50 PASS (841 vs 1,078 ms); input tokens PASS (321 vs 1,485).
80 of the 112 answerable questions (71.4%) get a correct reading that passes the checks (nova_rag 63, 56.2%);
the other 32 fall back to today's answer. **Decision: PASS, golden 27/27 through the dev and prod APIs; live on prod in release-4f91fb8 (10 Dec 2026).**

### Open weights on dev only: Qwen3-4B + QLoRA (10 Dec 2026, `eval/results/reader_qlora_dev_2026-12-10.json`)
QLoRA adapters (r=16, NF4 base) trained on SageMaker (us-east-1, ml.g5.xlarge; pilot $0.31, full $1.57, rw $3.49),
served as LoRA on bf16 Qwen3-4B-Instruct-2507 by vLLM 0.35.0 on one g5.xlarge (destroyed after). Dev 60 only: no
sealed set was run for these arms, and the product checks were tuned on the same dev questions.

| Arm | Correct | Wrong | Invalid | Correct + passes checks (of 48) | Wrong after checks | p50 ms | Input tokens |
|---|---|---|---|---|---|---|---|
| qwen_few (untuned) | 60.0% | 31.7% | 8.3% | 21 | 1.7% | 958 | 1,883 |
| qlora_pilot (1,000 rows) | 81.7% | 16.7% | 1.7% | 40 | 0.0% | 1,259 | 97 |
| qlora_full | 90.0% | 10.0% | 0.0% | 45 | 0.0% | 1,259 | 97 |
| qlora_rw | 90.0% | 10.0% | 0.0% | 45 | 0.0% | 1,288 | 325 |
| nova_tuned_rw (prod) | 83.3% | 11.7% | 5.0% | 39 | 0.0% | 842 | 321 |

Reading: the tuned open model reads more questions right on dev; the managed Nova reader is faster per call and
costs nothing idle. vLLM bench of qlora_rw (`docs/evidence/vllm_bench.md`): 27.6 req/s at 64 concurrent, prefix
cache on (11.4 off); JSON guidance free for the tuned adapter; the GPU box beats Nova Micro on cost only above a
steady 17.8 req/s. Decision: prod keeps Nova (serverless, sealed-tested). Moving to the Qwen adapter would need its
own fresh sealed set and a scale-to-zero host (for example Bedrock Custom Model Import).

</details>

### Shown on the page (22 Dec 2026)
Two chips on the home page start the reader, the answer names it ("Amazon Nova Micro (fine-tuned)"), and its call is a
model span in the answer's trace. Public responses never carry the deployment's AWS address
(`agentic_reporting/core/providers/model_names.py`, `tests/agents/sales_chat/test_reader_shown.py`); audit lines and CloudWatch spans keep it.
The page and the privacy page no longer say everything runs in Mumbai, because this call goes to us-east-1.
Read time on dev and prod, 41 traced calls to 22 Dec 2026: about 0.8 s typical, 3.1 s at most (a cold
connection), no timeouts against the 4 s limit.

### Rankings in sort words, their direction, and a second call (23 Dec 2026)
The reader sometimes writes `"order":"desc","limit":5` instead of `"order":"top","n":5`. The rule was "an invalid reply
is never repaired", so a visitor saw "Not found". Three rules replace it:

1. **Code reads that one spelling**, only when the question's own words give the same direction ("most" = top,
   "least" = bottom; `metric_words.ranking_direction`). The reader once wrote `desc` for "the least online profit":
   that is refused.
2. **Every ranking's direction is checked** against the question's words. Before this, a reading with the opposite
   direction passed the checks.
3. **Any other invalid reply is asked once more**, inside the same 4 s limit.

Measured on the deployed reader, development questions only (no sealed set was run again):

| "Which 5 states placed the most online orders in 2012?" | Invalid first replies | Read right in the end |
|---|---|---|
| Today's rule, morning runs | 14 of 274 | not tried |
| Second call only, one hour later | 36 of 150 | 136 of 150 (2 of the rest were timeouts) |
| All three rules | 43 of 150 | **150 of 150** |

The share of invalid replies moved from about 5% to about 30% within hours, on the same model and the same words, at
temperature 0. So a second call alone is not enough. With all three rules, the 60 development questions asked twice gave
0 wrong readings that passed the checks, and 2 replies stayed invalid. The direction rule agrees with the label of 2,926
of 2,936 ranking examples in the training data; 9 of the rest contain both kinds of word, 1 has a wrong label.
The log line of an answer carries `reader_calls` and `reader_respelled`. The scores in the tables above were measured
before these rules.

### A value in the wrong column moves to its only column (23 Dec 2026)
The reader sometimes puts a value in the wrong column: "Pacific" as a sales region, when it is a territory group. The checks
refused it, so the visitor saw "Not found". Now code moves the value when **exactly one** governed column has it
(`reader.settle_columns`). A value of two columns ("Canada" is a country and a region) is never moved, and the moved reading
passes the same checks as any other.

- **Is it safe?** In the training data, 1,814 labelled filter values belong to one column only. It was the labelled column
  every time.
- **Does it help?** On the deployed reader, 60 development questions asked twice, readings that are right and pass the checks
  went from 77 to 85 of 120. Four questions changed, each both times, from refused to right. No wrong reading passed.
