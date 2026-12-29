# 8. How do we know it works, and keeps working?

**In one line:** Tests check the code; evals measure the AI; both run on every push.

## The idea
Testing asks: does the code do what it says?
Evaluation asks: is the AI good enough?
Tests use fake models, so they are free and give the same result every time.
Golden sets hold inputs with known right answers.
Some inputs are built to fail, to prove each check can fail.

## Picture

```mermaid
flowchart LR
    A[Every push] --> B["Unit tests (fake model)"]
    A --> C["Golden sets (fake model)"]
    A --> D[Inputs built to fail]
    B --> E[CI result]
    C --> E
    D --> E
    F["Real-model benchmarks (on demand)"] --> G[Results saved in the repo]
```

## How it works here
- Fake models stand in for real ones. CI needs no keys at all.
- pytest collects 1,048 tests (counted on 5 Dec 2026).
- 5 golden reports list the sections and facts each report must have.
- 34 golden chat questions: 27 answered, 2 ask back, 3 not understood, 2 refused.
- Built-to-fail inputs: a made-up number, unsafe SQL, a dropped filter.
- Real-model benchmarks run on demand, and their results are committed.

CI runs the full test suite once, then the evals and the builds side by side. The header of `.github/workflows/ci.yml` lists every job.

## Try it

```
pytest -q
python -m eval.report_eval --fake
python -m eval.chat_eval --fake
```

## Common mistakes
- Tests that call a real model. They are slow, cost money and fail at random.
- A test that always passes. It may be testing nothing.
- Changing a prompt without a benchmark. Here one change broke 10 of 48 answers.

## New words

| Word | Meaning |
|---|---|
| unit test | A small test of one piece of code. |
| pytest | The tool that runs the Python tests. |
| evaluation (eval) | Measuring the AI's results on a fixed set of examples. |
| golden set | Inputs with known correct results, used as a test. |
| fake model (fake provider) | A small stand-in that acts like a model but never changes. |
| negative control | A test input built to fail, proving the check can fail. |
| CI | Continuous integration: tests that run on every push. |
| benchmark | Running real models on a golden set and measuring accuracy, cost and speed. |
| prompt | The text you send to a model. |
| push | Sending your code changes to the shared repository. |

<details>
<summary>More detail (open when you need it)</summary>

> Updated 5 Dec 2026: the summary above reflects the current code; the text below is the original record.

### Two different questions

* **Testing** asks: does the code do what it says? Same input, same output, every time.
* **Evaluation** asks: is the AI good enough? The model's output varies, so you measure it on
  a fixed set of examples and look at the rate.

An AI system needs both. Most failed AI projects had only demos.

### The layers

| Layer | What it checks | Calls a real model? | Runs |
|---|---|---|---|
| Unit tests (`tests/`, 151) | each piece: spec rules, SQL guard, checker, linker, chatbot steps | no | every push (CI) |
| Golden evals with fakes (`eval/*_eval.py --fake`) | the whole pipeline end to end, with known answers | no | every push (CI) |
| Negative controls | that each gate can actually fail | no | every push (CI) |
| Benchmarks (`--provider bedrock-converse`) | real model accuracy, cost, latency | yes | on demand; results committed |

### Decision: tests never touch the network

**What goes wrong otherwise.** Tests that call a real model are slow, cost money, need keys in
CI, and fail randomly when the model has a bad day.

**What we do.** Tests use **fake providers**: small classes that behave like a model but are
fixed. One writes correct prose from the facts. One adds a made-up number on purpose. One
returns the hand-written SQL for a golden question. CI runs with no keys at all.

### Decision: golden sets define "correct"

A **golden set** is a list of inputs with the known right result:

* `eval/datasets/golden/sales_mbr.json`, `ops_weekly.json`: each report section must exist and
  mention its required facts; nothing may be unverified.
* `chat_questions_adventureworks.json`: 22 chatbot questions. 16 must be answered, and for
  each the expected metric, tables, filters, dates and result rows are written down. Two must
  get a clarifying question, three a "not understood", one a refusal.

**Reference answers are computed independently.** Each answered question has hand-written
`reference_sql` with the dates and names typed out. The eval re-runs it every time and fails if
the data no longer gives the stored answer, so the golden set cannot silently drift.

### Decision: prove the gate can fail (negative controls)

**What goes wrong otherwise.** A test that always passes might be testing nothing. An eval that
compares two empty results says "match".

**What we do.** Every eval run includes providers built to fail:

| Control | What it does | Must happen |
|---|---|---|
| fabricating model | adds "987,654.3" to a report | caught and marked `[unverified]` |
| unsafe SQL | answers every question with `UPDATE` | refused 16 of 16, nothing executed |
| drops the filter | the right SQL with its filters and dates removed | refused 16 of 16 |
| no rows | the right SQL that returns nothing | 0 matches |

If any control passes, the eval fails. This is the testing version of "trust, but verify".

### Decision: test the checker by attacking it (mutation testing)

Chapter 5: 53 corruptions of correct numbers; every one beyond tolerance must be rejected.
46 of 46 are. When a real-model run found a new escape, it became a permanent test.

### Decision: benchmarks are code, and their results are committed

`eval/model_bench.py` (reports) and `eval/chat_eval.py` (chatbot) call real models on the
golden sets, three runs each, and write JSON to `eval/results/`. Those files are committed, so
every number in the README links to its evidence.

### Decision: a prompt change is a code change

**What goes wrong otherwise.** Someone "improves" a prompt, it reads better, and accuracy
quietly drops.

**What happened here.** We tried giving the model each metric as a ready-made SELECT item. It
sounded clearer. The benchmark said otherwise: at least 10 of 48 answers went wrong, against
none before. It was reverted the same hour. Prompts change only with a benchmark run before
and after.

### What CI runs on every push

A change to documents alone runs only the lint job. These are the main jobs:

| Job | What |
|---|---|
| test | the full test suite, once, on Python 3.12; it fails when a test skips that could have run |
| eval | golden reports (3 providers, one fabricating) and golden schema questions |
| chat-eval | downloads AdventureWorks (pinned, checksummed), runs the 22 chatbot questions and the three controls |
| lint | ruff (pinned version), the code map, the release record |
| stores, graphdb | the tests that need a real Postgres, Redis or Neo4j |
| docker | the image builds and runs a report end to end with the fake model |
| k8s | the Kubernetes manifests render |

**In an enterprise.** The same layers, plus: evals on a sample of real (anonymised) questions,
online monitoring of answer quality and cost, and an eval gate before every model or prompt
change goes to production. This repo has such a gate ([ADR-0057](../adr/0057-prompts-agents-and-releases-have-versions.md)); it ran once on
the real models, by hand, and refused a release whose ticket prompt was unclear.

</details>

Next: [9. Security](09-security.md)
