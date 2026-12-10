# finetuning/data/: the training data

## reader/ (question reader, `reader-v1`)

Rebuild (seconds, $0, byte-for-byte the same; the manifest's hashes prove it):

```
python -m finetuning.reader.generate
```

| File | In git | What it is |
|---|---|---|
| `manifest.json` | yes | counts per split, kind and metric; drops with reasons; the G1 data gate; sha256 of every file |
| `schema.json` | yes | JSON schema of the typed request (for structured output) |
| `sample.jsonl` | yes | 54 train rows, 6 per kind, to read without rebuilding |
| `examples.jsonl` | no | the canonical rows: id, split, kind, family, metric, status, question, request |
| `hf/{train,val,val_heldout}.jsonl` | no | chat messages (system, user, assistant) for QLoRA on an open model |
| `nova/{train,val,val_heldout}.jsonl` | no | Bedrock `bedrock-conversation-2024` records for Nova Micro customization |

**Sizes:** train 9,480 (7,280 answers, 700 ask-backs, 1,500 refusals), val 948, val_heldout 948.
Every one of the 13 metrics x 7 answer kinds (total, filter, group, rank, trend, compare, combo)
has 80 train examples.

**What "verified" means:** every label is checked by code before it is kept: the metric is governed,
each column is reachable from the metric's table by joins, each filter phrase is a real value of
its column, and the product's own `timeframe` parser reads exactly the labelled time phrase, grain
and comparison. A failure is dropped and counted in the manifest.

**Splits:** `train` and `val` share templates; `val_heldout` uses only held-out templates, words and
values (about 15% of product, model, reseller, state and promotion values) that never appear in
train. Questions are unique across splits, and none matches an evaluation set
(`eval/datasets/golden/`, including the hand-written plain-words sets once they exist).

**Not here:** the sealed test. It is written by a person (plan phase 3), never by this generator.

**Source:** AdventureWorks DW (Microsoft sample, MIT), loaded by `samples/load_adventureworks.py`. No
customer data: the refusal examples teach the model to refuse questions that ask for it.
