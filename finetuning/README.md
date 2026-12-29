# finetuning/: code, data and models of the question reader

A second project, the section writer (ADR-0027), was retired on 9 Dec 2026 with a negative result
([evidence](../docs/evidence/fine_tuning_section_writer.md)). Its last commit is fbe6688.

```
finetuning/
├── reader/            CODE: the question reader (ADR-0032, active). A small tuned model reads a
│                      sales question into a typed request; code checks it and compiles the SQL.
├── train_job.py       CODE: the Nova training request and the check of its file; nova.py = its limits and prices.
├── data/              DATA: what the generators write. Small files committed, big files rebuilt.
│   └── reader/        manifest.json, schema.json, sample.jsonl (+ git-ignored jsonl, hf/, nova/)
└── models/            MODELS: one model card per tuned model. Weights live in S3, never in git.
    └── reader/
```

## The question reader, in order

| Step | Command | Output | Cost |
|---|---|---|---|
| 1. Data set | `python -m finetuning.reader.generate` | `data/reader/` (11,376 examples, G1 gate in the manifest) | $0 |
| 2. Rewording (plan phase 5) | not built yet | reworded, round-trip-verified copies | ~$4 cap |
| 3. Gap check G0 (plan phase 4) | not built yet; needs the 200 hand-written questions | `eval/results/` | ~$5 cap |
| 4. Pilot and training | not built yet (`train_qlora.py`, `sm_job.py`; Nova via `train_job.py`) | job ARNs, adapters in S3 | ~$26 cap |
| 5. vLLM serving test | `python -m finetuning.reader.make_bench_prompts`, then `infra/finetune_evidence/` | matrix JSON in S3 | ~$8 cap |

Training waits for G0: if a small untuned model with retrieval already reads as well as the
large one, there is no reason to fine-tune, and the build stops (plan rule "no gap, no build").

## Reader code (`reader/`)

| File | Its job |
|---|---|
| `config.py` | every size, seed, split rule and the G1 thresholds |
| `schema.py` | `ReadRequest` (the typed request), the short system prompt, the JSON schema |
| `vocab.py` | governed metrics and columns from `specs/`, values from the warehouse, join reachability, plain words |
| `families.py` | question templates per kind; the last two of each list are held out |
| `verify.py` | the label is the KPI: each example is checked with the product's own parsers |
| `generate.py` | generate, verify, de-duplicate, split, write all formats and the manifest |
| `make_bench_prompts.py` | prompts for the vLLM serving test |
