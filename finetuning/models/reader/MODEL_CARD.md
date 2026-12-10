# Model card: the question reader

Status: **not trained.** Fill every field from a finished job; leave a field empty rather than guess.

| Field | Nova Micro | Open model (QLoRA) |
|---|---|---|
| Base model and licence | `amazon.nova-micro-v1:0` | `Qwen/Qwen3-4B-Instruct-2507`, Apache-2.0 (re-check on the day) |
| Data | `finetuning/data/reader/manifest.json` sha256: | same |
| Training job | ARN: | SageMaker job name: |
| Hyperparameters | | |
| Loss curve | | |
| Weights / adapter | custom model ARN: | `s3://.../reader/adapter/` |
| G2 pilot | | |
| G3 promotion (sealed 140, run once) | | |
| Served at | custom model deployment ARN: | vLLM test only (phase 8) |

**Intended use:** read one AdventureWorks sales question into the typed request in
`finetuning/reader/schema.py`, only when the word matcher fails or ties. Code checks every field and
compiles the SQL; any failure returns today's "not understood". **Not for:** writing SQL, dates or
answers; any other warehouse without a new data set.
