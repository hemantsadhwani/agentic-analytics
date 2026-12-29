"""The Nova Micro training job: check the file, build the request, estimate the cost. Calls nothing.

``finetuning/reader/nova_job.py`` sends the request. Nova Micro can be fine-tuned only in us-east-1,
so the job, the S3 bucket it reads and the tuned model live there, not in Mumbai. That is fine for
public sample data.

API fields (request syntax, required: baseModelIdentifier, customModelName, jobName,
outputDataConfig, roleArn, trainingDataConfig). Source, read 2026-12-05:
    https://docs.aws.amazon.com/bedrock/latest/APIReference/API_CreateModelCustomizationJob.html
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from finetuning import nova as config

_NAME = re.compile(r"^[a-zA-Z0-9](-*[a-zA-Z0-9+\-.])*$")     # jobName pattern (API reference)
_MODEL_NAME = re.compile(r"^([0-9a-zA-Z][_-]?){1,63}$")       # customModelName pattern
_S3 = re.compile(r"^s3://[a-z0-9][a-z0-9.\-]{1,61}[a-z0-9](/.*)?$")


# ------------------------------------------------------------------ the file
def validate_jsonl(path: str | Path) -> tuple[list[str], int, int]:
    """``(problems, records, estimated tokens)``. An empty problem list means it looks valid.

    The rules from the Nova data page (fine-tune-prepare-data-understanding.html): one JSON
    object per line; ``schemaVersion`` a string; ``system`` optional; ``messages`` start with
    ``user``, end with ``assistant``, roles alternate; text only; no reserved word; at most
    32k tokens per record; 8 to 20,000 records for Micro."""
    problems: list[str] = []
    n = tokens = 0
    for i, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        n += 1
        try:
            rec = json.loads(line)
        except json.JSONDecodeError as e:
            problems.append(f"line {i}: not JSON ({e.msg})")
            continue
        problems += [f"line {i}: {p}" for p in record_problems(rec)]
        tokens += math.ceil(len(line) / config.CHARS_PER_TOKEN)
    if not config.NOVA_MIN_SAMPLES <= n <= config.NOVA_MAX_SAMPLES:
        problems.append(f"{n} records; Nova Micro needs {config.NOVA_MIN_SAMPLES} to "
                        f"{config.NOVA_MAX_SAMPLES}")
    return problems, n, tokens


def record_problems(rec: Any) -> list[str]:
    if not isinstance(rec, dict):
        return ["not a JSON object"]
    out = []
    if not isinstance(rec.get("schemaVersion"), str):
        out.append("schemaVersion must be a string")
    system = rec.get("system", [])
    if not isinstance(system, list) or not all(isinstance(s, dict) and isinstance(s.get("text"), str)
                                               for s in system):
        out.append("system must be a list of {text}")
    msgs = rec.get("messages")
    if not isinstance(msgs, list) or len(msgs) < 2:
        return [*out, "messages must hold a user turn and an assistant turn"]
    roles = [m.get("role") if isinstance(m, dict) else None for m in msgs]
    if roles[0] != "user" or roles[-1] != "assistant":
        out.append("messages must start with user and end with assistant")
    if any(a == b for a, b in zip(roles, roles[1:], strict=False)) or set(roles) - {"user", "assistant"}:
        out.append("roles must alternate user / assistant")
    for m in msgs:
        content = m.get("content") if isinstance(m, dict) else None
        if not isinstance(content, list) or not content or not all(
                isinstance(c, dict) and set(c) == {"text"} and isinstance(c["text"], str)
                and c["text"].strip() for c in content):
            out.append("each turn's content must be a non-empty list of {text}")
            break
    blob = json.dumps(rec)
    out += [f"contains the reserved word {w!r}" for w in config.NOVA_RESERVED if w in blob]
    if len(blob) / config.CHARS_PER_TOKEN > config.NOVA_MAX_TOKENS:
        out.append(f"over {config.NOVA_MAX_TOKENS} tokens (estimate)")
    return out


# ------------------------------------------------------------------ the request
def hyper_parameters(records: int, epochs: int = config.EPOCHS,
                     learning_rate: float = config.LEARNING_RATE) -> dict[str, str]:
    """String to string, as the API wants. Warm-up steps = records / 640 (the docs' advice)."""
    if not 1 <= epochs <= 5:
        raise ValueError("epochCount must be 1 to 5 for Nova")
    if not 1e-6 <= learning_rate <= 1e-4:
        raise ValueError("learningRate must be 1e-6 to 1e-4 for Nova")
    return {"epochCount": str(epochs), "learningRate": f"{learning_rate:g}",
            "learningRateWarmupSteps": str(min(100, records // config.WARMUP_DIVISOR))}


@dataclass(frozen=True)
class S3Places:
    """Where the job reads its training data and where it writes the model, as s3:// URIs."""

    train_s3: str
    output_s3: str


def build_request(*, job_name: str, model_name: str, role_arn: str, places: S3Places,
                  hyper: dict[str, str]) -> dict[str, Any]:
    """The ``CreateModelCustomizationJob`` request body. No validation data on purpose: the
    test months are for the arms, never for the job (that would be a peek)."""
    train_s3, output_s3 = places.train_s3, places.output_s3
    if not _NAME.match(job_name) or len(job_name) > 63:
        raise ValueError(f"bad job name {job_name!r}")
    if not _MODEL_NAME.match(model_name):
        raise ValueError(f"bad custom model name {model_name!r}")
    for label, uri in (("train_s3", train_s3), ("output_s3", output_s3)):
        if not _S3.match(uri):
            raise ValueError(f"{label} must be s3://bucket/key, got {uri!r}")
    return {
        "jobName": job_name, "customModelName": model_name, "roleArn": role_arn,
        "baseModelIdentifier": config.NOVA_BASE_MODEL, "customizationType": "FINE_TUNING",
        "hyperParameters": hyper,
        "trainingDataConfig": {"s3Uri": train_s3}, "outputDataConfig": {"s3Uri": output_s3},
        "jobTags": [config.TAG], "customModelTags": [config.TAG],
    }


def estimate(tokens: int, epochs: int) -> tuple[int, str]:
    """``(tokens trained, cost line)``. Training is billed on tokens x epochs (Bedrock pricing
    page). The price itself is ``config.NOVA_MICRO_TRAINING_USD_PER_1K_TOKENS``: unset until
    someone reads it off the pricing page."""
    trained = tokens * epochs
    price = config.NOVA_MICRO_TRAINING_USD_PER_1K_TOKENS
    if price is None:
        return trained, ("price not set: put Nova Micro's training price per 1,000 tokens from "
                         "https://aws.amazon.com/bedrock/pricing/ in finetuning/nova.py "
                         "(NOVA_MICRO_TRAINING_USD_PER_1K_TOKENS), then run again")
    store = config.NOVA_MICRO_STORAGE_USD_PER_MONTH
    return trained, (f"about ${trained / 1000 * price:.2f} to train (estimate, {trained:,} tokens "
                     f"x ${price}/1K)" + (f", plus ${store:.2f} a month to keep the model"
                                          if store is not None else ""))
