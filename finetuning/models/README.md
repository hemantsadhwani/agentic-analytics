# finetuning/models/: one model card per tuned model

Weights and adapters never go in git (`.gitignore`). They live in S3 under the project's evidence
bucket, and a model card here points to them with the hashes that tie a model to its data.

| Model | Card | Status |
|---|---|---|
| Question reader, Nova Micro (Bedrock customization, us-east-1) | [reader/MODEL_CARD.md](reader/MODEL_CARD.md) | not trained |
| Question reader, Qwen3-4B-Instruct-2507 + QLoRA (SageMaker spot) | [reader/MODEL_CARD.md](reader/MODEL_CARD.md) | not trained |

A card is filled only from a finished job: the job ARN, the data manifest's sha256, the base model and
its licence, the hyperparameters, the loss curve, the gate results (G2, G3) and where it is served.
