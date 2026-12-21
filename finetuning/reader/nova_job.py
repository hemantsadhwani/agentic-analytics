"""The question reader on Nova Micro: pilot or full training, then an on-demand deployment.

    python -m finetuning.reader.nova_job setup             # bucket + role in us-east-1 (idempotent)
    python -m finetuning.reader.nova_job pilot [--wait]    # 1,000 stratified train rows
    python -m finetuning.reader.nova_job full  [--wait]    # every train row
    python -m finetuning.reader.nova_job deploy --tag pilot|full [--wait]
    python -m finetuning.reader.nova_job status
    python -m finetuning.reader.nova_job cleanup           # deployments, models, bucket, role

Nova Micro can be tuned only in us-east-1, so the data, the job and the deployment live there
(public sample data; ADR-0032 says so). The request body and the file checks are reused from the
section writer (``finetuning.section_writer.train_job``). Every step writes what it did to
``eval/results/nova_reader_state.json`` so a later step (or a later session) resumes from it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from finetuning.reader import config
from finetuning.section_writer import train_job

REGION = "us-east-1"
ACCOUNT = "224348101366"
BUCKET = f"aref-reader-ft-{ACCOUNT}"
ROLE = "aref-reader-nova"
TAGS = {"project": "agentic", "component": "reader-finetune"}
STATE = config.ROOT / "eval" / "results" / "nova_reader_state.json"
PILOT_SIZE = 1000
EPOCHS = 2
LEARNING_RATE = 1e-5


# ------------------------------------------------------------------ data (pure)
def train_rows() -> list[dict[str, Any]]:
    """Train rows of examples.jsonl, in the order nova/train.jsonl was written."""
    text = (config.DATA_DIR / "examples.jsonl").read_text(encoding="utf-8")
    rows = [json.loads(x) for x in text.splitlines() if x.strip()]
    return [r for r in rows if r["split"] == "train"]


def stratified_indices(rows: list[dict[str, Any]], n: int, seed: int = config.SEED) -> list[int]:
    """``n`` row indices, each (kind, metric-or-family) cell sampled in proportion to its size,
    so the pilot keeps the full set's answer / ask-back / refuse mix. Deterministic for a seed."""
    cells: dict[tuple[str, str], list[int]] = defaultdict(list)
    for i, r in enumerate(rows):
        cells[(r["kind"], str(r.get("metric") or r["family"].split(":")[0]))].append(i)
    rng = random.Random(seed)
    for idx in cells.values():
        rng.shuffle(idx)
    n = min(n, len(rows))
    quota = {k: (n * len(v)) // len(rows) for k, v in cells.items()}
    by_rest = sorted(cells, key=lambda k: (-((n * len(cells[k])) % len(rows)), k))
    for k in by_rest[: n - sum(quota.values())]:
        quota[k] += 1
    return sorted(i for k in sorted(cells) for i in cells[k][: quota[k]])


def write_subset(tag: str) -> tuple[Path, str, int]:
    """Write the training file for ``tag`` (pilot = 1,000 stratified rows, full = all)."""
    lines = (config.DATA_DIR / "nova" / "train.jsonl").read_text(encoding="utf-8").splitlines()
    lines = [x for x in lines if x.strip()]
    rows = train_rows()
    if len(rows) != len(lines):
        raise RuntimeError(f"examples.jsonl train rows {len(rows)} != nova/train.jsonl lines {len(lines)}")
    keep = stratified_indices(rows, PILOT_SIZE) if tag == "pilot" else list(range(len(lines)))
    if tag == "rw":     # full set: reworded questions (reword.py) + the names prompt (READER_PROMPT)
        from agentic_reporting.read_request import READER_PROMPT
        rw = [json.loads(x) for x in (config.DATA_DIR / "reworded.jsonl").read_text(encoding="utf-8")
              .splitlines() if x.strip()]
        if [r["id"] for r in rw] != [r["id"] for r in rows]:
            raise RuntimeError("reworded.jsonl rows do not line up with the train rows")
        recs = [json.loads(x) for x in lines]
        for rec, row in zip(recs, rw, strict=True):
            rec["system"] = [{"text": READER_PROMPT}]
            rec["messages"][0]["content"] = [{"text": row["question"]}]
        lines = [json.dumps(r, ensure_ascii=False) for r in recs]
    out = config.DATA_DIR / "nova" / f"train_{tag}.jsonl"
    text = "\n".join(lines[i] for i in keep) + "\n"
    out.write_text(text, encoding="utf-8")
    return out, hashlib.sha256(text.encode("utf-8")).hexdigest(), len(keep)


# ------------------------------------------------------------------ state
def load_state() -> dict[str, Any]:
    return json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}


def save_state(state: dict[str, Any]) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=1, default=str), encoding="utf-8")


def update_state(tag: str, **fields: Any) -> dict[str, Any]:
    """Re-read, merge one tag's fields, write: two waiters (pilot, full) share the file."""
    state = load_state()
    state.setdefault(tag, {}).update(fields)
    save_state(state)
    return state


# ------------------------------------------------------------------ AWS
def _session():
    import boto3
    return boto3.Session(profile_name="agentic", region_name=REGION)


def setup() -> str:
    """Bucket + customization role, idempotent. Returns the role ARN."""
    s = _session()
    s3, iam = s.client("s3"), s.client("iam")
    try:
        s3.head_bucket(Bucket=BUCKET)
    except Exception:  # noqa: BLE001 - missing or not ours: create
        s3.create_bucket(Bucket=BUCKET)
        s3.put_public_access_block(Bucket=BUCKET, PublicAccessBlockConfiguration={
            "BlockPublicAcls": True, "IgnorePublicAcls": True,
            "BlockPublicPolicy": True, "RestrictPublicBuckets": True})
        s3.put_bucket_tagging(Bucket=BUCKET, Tagging={"TagSet": [{"Key": k, "Value": v}
                                                                for k, v in TAGS.items()]})
    trust = {"Version": "2012-10-17", "Statement": [{
        "Effect": "Allow", "Principal": {"Service": "bedrock.amazonaws.com"}, "Action": "sts:AssumeRole",
        "Condition": {"StringEquals": {"aws:SourceAccount": ACCOUNT},
                      "ArnEquals": {"aws:SourceArn":
                                    f"arn:aws:bedrock:{REGION}:{ACCOUNT}:model-customization-job/*"}}}]}
    policy = {"Version": "2012-10-17", "Statement": [{
        "Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject", "s3:ListBucket"],
        "Resource": [f"arn:aws:s3:::{BUCKET}", f"arn:aws:s3:::{BUCKET}/*"]}]}
    try:
        arn = iam.get_role(RoleName=ROLE)["Role"]["Arn"]
    except iam.exceptions.NoSuchEntityException:
        arn = iam.create_role(RoleName=ROLE, AssumeRolePolicyDocument=json.dumps(trust),
                              Tags=[{"Key": k, "Value": v} for k, v in TAGS.items()])["Role"]["Arn"]
        time.sleep(10)                                   # IAM is eventually consistent
    iam.put_role_policy(RoleName=ROLE, PolicyName="s3", PolicyDocument=json.dumps(policy))
    return arn


def train(tag: str, wait: bool) -> dict[str, Any]:
    path, sha, n = write_subset(tag)
    problems, records, tokens = train_job.validate_jsonl(path)
    if problems:
        raise SystemExit(f"{path}: {len(problems)} problems, first: {problems[0]}")
    role = setup()
    key = f"reader/{tag}/train.jsonl"
    _session().client("s3").upload_file(str(path), BUCKET, key)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M")
    request = train_job.build_request(
        job_name=f"aref-reader-{tag}-{stamp}", model_name=f"aref-reader-{tag}-{stamp}", role_arn=role,
        places=train_job.S3Places(f"s3://{BUCKET}/{key}", f"s3://{BUCKET}/reader/{tag}/out/"),
        hyper=train_job.hyper_parameters(records, EPOCHS, LEARNING_RATE))
    request["jobTags"] = request["customModelTags"] = [{"key": k, "value": v} for k, v in TAGS.items()]
    trained, cost = train_job.estimate(tokens, EPOCHS)
    arn = _session().client("bedrock").create_model_customization_job(**request)["jobArn"]
    state = load_state()
    state[tag] = {"job_arn": arn, "records": n, "sha256": sha, "tokens_est": tokens,
                  "tokens_trained_est": trained, "cost_est": cost, "submitted": datetime.now(UTC).isoformat(),
                  "hyper": request["hyperParameters"]}
    save_state(state)
    print(f"{tag}: submitted {arn} ({n} records, {cost})")
    if wait:
        wait_job(tag)
    return state[tag]


def wait_job(tag: str, poll: int = 120) -> str:
    br = _session().client("bedrock")
    state = load_state()
    arn = state[tag]["job_arn"]
    while True:
        job = br.get_model_customization_job(jobIdentifier=arn)
        status = job["status"]
        if status in ("Completed", "Failed", "Stopped"):
            break
        print(f"  {tag}: {status} {datetime.now(UTC):%H:%M:%S}", flush=True)
        time.sleep(poll)
    update_state(tag, status=status, model_arn=job.get("outputModelArn"), ended=job.get("endTime"),
                 failure=job.get("failureMessage"))
    print(f"{tag}: {status} {job.get('outputModelArn') or job.get('failureMessage')}")
    return status


def deploy(tag: str, wait: bool) -> str:
    """On-demand custom-model deployment: no idle charge, billed per token like base Nova Micro."""
    br = _session().client("bedrock")
    state = load_state()
    model = state[tag]["model_arn"]
    name = f"aref-reader-{tag}"
    existing = [d for d in br.list_custom_model_deployments()["modelDeploymentSummaries"]
                if d["customModelDeploymentName"] == name]
    if existing:
        dep = existing[0]["customModelDeploymentArn"]
    else:
        dep = br.create_custom_model_deployment(
            modelDeploymentName=name, modelArn=model,
            tags=[{"key": k, "value": v} for k, v in TAGS.items()])["customModelDeploymentArn"]
    update_state(tag, deployment_arn=dep)
    while wait:
        st = br.get_custom_model_deployment(customModelDeploymentIdentifier=dep)["status"]
        if st != "Creating":
            update_state(tag, deployment_status=st)
            break
        time.sleep(30)
    print(f"{tag}: deployment {dep}")
    return dep


def status() -> None:
    print(json.dumps(load_state(), indent=1, default=str))


def cleanup() -> None:
    s = _session()
    br, s3, iam = s.client("bedrock"), s.resource("s3"), s.client("iam")
    for d in br.list_custom_model_deployments()["modelDeploymentSummaries"]:
        if d["customModelDeploymentName"].startswith("aref-reader-"):
            br.delete_custom_model_deployment(customModelDeploymentIdentifier=d["customModelDeploymentArn"])
    for m in br.list_custom_models(nameContains="aref-reader-")["modelSummaries"]:
        br.delete_custom_model(modelIdentifier=m["modelArn"])
    bucket = s3.Bucket(BUCKET)
    bucket.objects.all().delete()
    bucket.delete()
    iam.delete_role_policy(RoleName=ROLE, PolicyName="s3")
    iam.delete_role(RoleName=ROLE)
    print("cleaned up: deployments, custom models, bucket, role")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m finetuning.reader.nova_job",
                                 description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=["setup", "pilot", "full", "rw", "deploy", "wait", "status", "cleanup"])
    ap.add_argument("--tag", choices=["pilot", "full", "ctx", "rw"], default="pilot")
    ap.add_argument("--wait", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "setup":
        print(setup())
    elif a.cmd in ("pilot", "full", "rw"):
        train(a.cmd, a.wait)
    elif a.cmd == "wait":
        wait_job(a.tag)
    elif a.cmd == "deploy":
        deploy(a.tag, a.wait)
    elif a.cmd == "status":
        status()
    else:
        cleanup()
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
