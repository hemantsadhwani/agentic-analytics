"""The open-weight arm: QLoRA on one SageMaker spot GPU (ml.g5.xlarge, ap-south-1).

    python -m finetuning.reader.sm_job pilot     # the same 1,000 rows the Nova pilot uses
    python -m finetuning.reader.sm_job full      # all train rows
    python -m finetuning.reader.sm_job status

Each run: write the train file + a manifest with its SHA-256 -> upload data, val and the source
bundle (``train_qlora.py`` + requirements) to S3 -> make sure the execution role exists -> start
a managed SPOT training job with runtime and wait caps and S3 checkpoints -> wait -> fetch the
adapter and ``training_meta.json`` -> publish the adapter unpacked under
``s3://<bucket>/finetune/adapters/reader-<tag>/`` (vLLM serves it as a LoRA) -> write
``eval/results/qlora_<tag>_meta.json`` with the job's billable seconds and cost.

The pilot subset is ``nova_job.stratified_indices(nova_job.train_rows(), 1000)`` so both arms
train on exactly the same rows. AWS profile ``agentic`` only (``AWS_PROFILE`` is forced).
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import sys
import tarfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from finetuning.reader import config
from finetuning.reader.nova_job import stratified_indices, train_rows

REGION = "ap-south-1"
PROFILE = "agentic"
BUCKET = "aref-dev-artifacts-224348101366"
PREFIX = "finetune/reader"
ADAPTER_PREFIX = "finetune/adapters"   # vLLM reads s3://<bucket>/finetune/adapters/reader-<tag>/, r <= 64
ROLE_NAME = "aref-reader-train"
INSTANCE = "ml.g5.xlarge"
IMAGE_TAG = "pytorch-training:2.7.1-gpu-py312-cu128-ubuntu22.04-sagemaker"
IMAGE = f"763104351884.dkr.ecr.{REGION}.amazonaws.com/{IMAGE_TAG}"
BASE_MODEL = "Qwen/Qwen3-4B-Instruct-2507"        # Apache-2.0 (HF card, checked 10 Dec 2026)
PILOT_SIZE = 1000
USD_PER_HOUR = 1.69     # ml.g5.xlarge training, ap-south-1, on-demand (Price List API, 10 Dec 2026)
PRICES = {"ml.g5.xlarge": 1.69, "ml.g6.xlarge": 1.353}   # same source and date
# Spot first. On 10 Dec 2026 Mumbai had no g5 or g6 training capacity (spot: "Insufficient capacity
# ... retrying"; on-demand: "waiting for capacity"), so ``--on-demand``, ``--instance`` and
# ``--region us-east-1`` exist as fallbacks. The job's data then sits in a us-east-1 bucket (SageMaker
# reads S3 in its own region); the adapter is still published to the Mumbai bucket for serving.
REGIONS = {
    "ap-south-1": {"bucket": BUCKET, "prices": PRICES},
    "us-east-1": {"bucket": "aref-reader-qlora-224348101366-use1",
                  "prices": {"ml.g5.xlarge": 1.408, "ml.g6.xlarge": 1.127}},   # Price List API, 10 Dec
}
SPEND_CAP_USD = 10.0    # this arm, pilot + full
CAPS = {"pilot": {"runtime": 3600, "wait": 7200}, "full": {"runtime": 3 * 3600, "wait": 5 * 3600},
        "rw": {"runtime": 4 * 3600, "wait": 6 * 3600}}
EPOCHS = 2
BATCH = 8      # 16 ran out of the A10G's memory on 10 Dec 2026 (4B NF4 + LoRA, ~150-token chats)
HERE = Path(__file__).resolve().parent
HF_DIR = config.DATA_DIR / "hf"
STATE = config.DATA_DIR / "qlora_state.json"
RESULTS = config.ROOT / "eval" / "results"
REQUIREMENTS = ("transformers>=4.56,<5\npeft>=0.17\nbitsandbytes>=0.46\naccelerate>=1.0\n"
                "safetensors\n")
TAGS = [{"Key": "project", "Value": "agentic"}]


# ------------------------------------------------------------------ data (pure)
def subset_indices(tag: str, n_rows: int) -> list[int]:
    """Row indices for ``tag``: the shared stratified pilot, or every row."""
    if tag == "pilot":
        return stratified_indices(train_rows(), PILOT_SIZE)
    return list(range(n_rows))


def reprompt(line: str, system: str, user: str | None = None) -> str:
    """The same chat with a new system message (and, if given, a new user question); the
    assistant's request JSON is kept byte for byte."""
    rec = json.loads(line)
    msgs = [dict(m) for m in rec["messages"]]
    if msgs[0]["role"] != "system" or msgs[1]["role"] != "user" or msgs[-1]["role"] != "assistant":
        raise ValueError("expected system, user, assistant")
    msgs[0]["content"] = system
    if user is not None:
        msgs[1]["content"] = user
    return json.dumps({"messages": msgs}, ensure_ascii=False)


def rw_lines(train_lines: list[str], val_lines: list[str]) -> tuple[list[str], list[str]]:
    """Run "rw": reworded questions (reworded.jsonl, same order and ids as the train rows) under
    the serving prompt READER_PROMPT; validation is the usual val file, re-prompted the same way."""
    from agentic_reporting.agents.sales_chat.read_request import READER_PROMPT
    rows = [json.loads(x) for x in (config.DATA_DIR / "reworded.jsonl").read_text(
        encoding="utf-8").splitlines() if x.strip()]
    ids = [r["id"] for r in train_rows()]
    if [r["id"] for r in rows] != ids or len(rows) != len(train_lines):
        raise SystemExit("reworded.jsonl does not match the train rows (order, ids or count)")
    train = [reprompt(line, READER_PROMPT, r["question"])
             for line, r in zip(train_lines, rows, strict=True)]
    return train, [reprompt(line, READER_PROMPT) for line in val_lines]


def build_train(tag: str, lines: list[str], keep: list[int]) -> tuple[str, dict[str, Any]]:
    """``(train file text, manifest)``; the manifest carries the SHA-256 the trainer re-checks."""
    text = "\n".join(lines[i] for i in keep) + "\n"
    manifest = {
        "tag": tag, "rows": len(keep),
        "subset": {"pilot": "stratified pilot", "rw": "all, reworded, READER_PROMPT"}.get(tag, "all"),
        "source": "finetuning/data/reader/" + ("reworded.jsonl" if tag == "rw" else "hf/train.jsonl"),
        "source_sha256": hashlib.sha256(("\n".join(lines) + "\n").encode("utf-8")).hexdigest(),
        "indices_sha256": hashlib.sha256(json.dumps(keep).encode("utf-8")).hexdigest(),
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }
    return text, manifest


def source_bundle() -> bytes:
    """sourcedir.tar.gz: the trainer and its requirements (the container pip-installs them)."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in (("train_qlora.py", (HERE / "train_qlora.py").read_bytes()),
                           ("requirements.txt", REQUIREMENTS.encode("utf-8"))):
            info = tarfile.TarInfo(name)
            info.size, info.mtime = len(data), 0
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def cost_usd(billable_seconds: int, instance: str = INSTANCE, region: str = REGION) -> float:
    price = REGIONS[region]["prices"].get(instance, USD_PER_HOUR)
    return round(billable_seconds / 3600 * price, 3)


def image(region: str) -> str:
    return f"763104351884.dkr.ecr.{region}.amazonaws.com/{IMAGE_TAG}"


# ------------------------------------------------------------------ AWS
def _session(region: str = REGION):
    import boto3
    os.environ["AWS_PROFILE"] = PROFILE
    return boto3.Session(profile_name=PROFILE, region_name=region)


def ensure_bucket(sess, region: str) -> str:
    """The job-data bucket of ``region`` (Mumbai's exists; others are made here, private, tagged)."""
    bucket = REGIONS[region]["bucket"]
    s3 = sess.client("s3")
    try:
        s3.head_bucket(Bucket=bucket)
        return bucket
    except s3.exceptions.ClientError:
        pass
    kw = {} if region == "us-east-1" else {"CreateBucketConfiguration": {"LocationConstraint": region}}
    s3.create_bucket(Bucket=bucket, **kw)
    s3.put_public_access_block(Bucket=bucket, PublicAccessBlockConfiguration={
        "BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True,
        "RestrictPublicBuckets": True})
    s3.put_bucket_tagging(Bucket=bucket, Tagging={"TagSet": TAGS})
    s3.put_bucket_policy(Bucket=bucket, Policy=json.dumps({"Version": "2012-10-17", "Statement": [{
        "Sid": "HttpsOnly", "Effect": "Deny", "Principal": "*", "Action": "s3:*",
        "Resource": [f"arn:aws:s3:::{bucket}", f"arn:aws:s3:::{bucket}/*"],
        "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]}))
    return bucket


def ensure_role(sess) -> str:
    iam = sess.client("iam")
    trust = {"Version": "2012-10-17", "Statement": [{
        "Effect": "Allow", "Principal": {"Service": "sagemaker.amazonaws.com"},
        "Action": "sts:AssumeRole"}]}
    buckets = sorted({r["bucket"] for r in REGIONS.values()})
    policy = {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
         "Resource": [f"arn:aws:s3:::{b}/{PREFIX}/*" for b in buckets]},
        {"Effect": "Allow", "Action": "s3:ListBucket", "Resource": [f"arn:aws:s3:::{b}" for b in buckets],
         "Condition": {"StringLike": {"s3:prefix": [PREFIX, f"{PREFIX}/*"]}}},
        {"Effect": "Allow", "Action": ["logs:CreateLogGroup", "logs:CreateLogStream",
                                       "logs:PutLogEvents", "logs:DescribeLogStreams"],
         "Resource": "arn:aws:logs:*:*:log-group:/aws/sagemaker/*"},
        {"Effect": "Allow", "Action": "cloudwatch:PutMetricData", "Resource": "*"},
        {"Effect": "Allow", "Action": ["ecr:GetAuthorizationToken", "ecr:BatchCheckLayerAvailability",
                                       "ecr:GetDownloadUrlForLayer", "ecr:BatchGetImage"],
         "Resource": "*"},
    ]}
    try:
        arn = iam.get_role(RoleName=ROLE_NAME)["Role"]["Arn"]
    except iam.exceptions.NoSuchEntityException:
        arn = iam.create_role(RoleName=ROLE_NAME, AssumeRolePolicyDocument=json.dumps(trust),
                              Description="SageMaker QLoRA training for the question reader",
                              Tags=TAGS)["Role"]["Arn"]
        time.sleep(10)                                     # IAM propagation
    current = None
    with contextlib.suppress(iam.exceptions.NoSuchEntityException):
        current = iam.get_role_policy(RoleName=ROLE_NAME, PolicyName="reader-train")["PolicyDocument"]
    if current != policy:
        iam.put_role_policy(RoleName=ROLE_NAME, PolicyName="reader-train",
                            PolicyDocument=json.dumps(policy))
        time.sleep(20)                                     # IAM propagation
    return arn


def load_state() -> dict[str, Any]:
    return json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}


def save_state(state: dict[str, Any]) -> None:
    STATE.write_text(json.dumps(state, indent=1), encoding="utf-8")


def spent(state: dict[str, Any]) -> float:
    """Every run this arm paid for, including earlier failed or stopped attempts."""
    runs = [v for k, v in state.items() if k != "history"] + state.get("history", [])
    return round(sum(r.get("cost_usd") or 0.0 for r in runs), 3)


def start(tag: str, spot: bool = True, instance: str = INSTANCE, region: str = REGION) -> str:
    state = load_state()
    if spent(state) + cost_usd(CAPS[tag]["runtime"], instance, region) > SPEND_CAP_USD:
        raise SystemExit(f"refused: spent ${spent(state):.2f}; this run's cap could pass ${SPEND_CAP_USD}")
    lines = [x for x in (HF_DIR / "train.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    rows = train_rows()
    if len(rows) != len(lines):
        raise SystemExit(f"examples.jsonl train rows {len(rows)} != hf/train.jsonl lines {len(lines)}")
    val_path = HF_DIR / "val.jsonl"
    if tag == "rw":
        val_lines = [x for x in val_path.read_text(encoding="utf-8").splitlines() if x.strip()]
        lines, val_rw = rw_lines(lines, val_lines)
        val_path = HF_DIR / "val_rw.jsonl"
        val_path.write_text("\n".join(val_rw) + "\n", encoding="utf-8")
    text, manifest = build_train(tag, lines, subset_indices(tag, len(lines)))
    (HF_DIR / f"train_{tag}.jsonl").write_text(text, encoding="utf-8")
    sess = _session(region)
    bucket = ensure_bucket(sess, region)
    s3 = sess.client("s3")
    base = f"{PREFIX}/qlora/{tag}"
    s3.put_object(Bucket=bucket, Key=f"{base}/train/train.jsonl", Body=text.encode("utf-8"))
    s3.put_object(Bucket=bucket, Key=f"{base}/train/manifest.json",
                  Body=json.dumps(manifest, indent=1).encode("utf-8"))
    s3.upload_file(str(val_path), bucket, f"{base}/val/val.jsonl")
    s3.put_object(Bucket=bucket, Key=f"{base}/source/sourcedir.tar.gz", Body=source_bundle())
    role = ensure_role(sess)
    job = f"aref-reader-qlora-{tag}-{datetime.now(UTC):%Y%m%d-%H%M%S}"
    hp = {"sagemaker_program": "train_qlora.py",
          "sagemaker_submit_directory": f"s3://{bucket}/{base}/source/sourcedir.tar.gz",
          "sagemaker_region": region, "sagemaker_container_log_level": 20,
          "sagemaker_job_name": job,
          "base": BASE_MODEL, "tag": tag, "epochs": EPOCHS, "batch": BATCH, "grad-ckpt": 1}
    channel = lambda name: {  # noqa: E731
        "ChannelName": name, "InputMode": "File",
        "DataSource": {"S3DataSource": {"S3DataType": "S3Prefix", "S3DataDistributionType": "FullyReplicated",
                                        "S3Uri": f"s3://{bucket}/{base}/{name}/"}}}
    sess.client("sagemaker").create_training_job(
        TrainingJobName=job, RoleArn=role,
        AlgorithmSpecification={"TrainingImage": image(region), "TrainingInputMode": "File",
                                "EnableSageMakerMetricsTimeSeries": False},
        HyperParameters={k: json.dumps(v) for k, v in hp.items()},
        InputDataConfig=[channel("train"), channel("val")],
        OutputDataConfig={"S3OutputPath": f"s3://{bucket}/{base}/output/"},
        ResourceConfig={"InstanceType": instance, "InstanceCount": 1, "VolumeSizeInGB": 60},
        StoppingCondition={"MaxRuntimeInSeconds": CAPS[tag]["runtime"],
                           **({"MaxWaitTimeInSeconds": CAPS[tag]["wait"]} if spot else {})},
        EnableManagedSpotTraining=spot,
        CheckpointConfig={"S3Uri": f"s3://{bucket}/{base}/checkpoints/{job}/",
                          "LocalPath": "/opt/ml/checkpoints"},
        Environment={"HF_HOME": "/opt/ml/input/hf_cache", "TOKENIZERS_PARALLELISM": "false"},
        Tags=TAGS)
    if tag in state:
        state.setdefault("history", []).append(state[tag])
    state[tag] = {"job": job, "manifest": manifest, "started": datetime.now(UTC).isoformat(),
                  "spot": spot, "instance": instance, "region": region}
    save_state(state)
    print(f"started {job} ({manifest['rows']} rows, sha256 {manifest['sha256'][:12]}); "
          f"{instance} in {region}, spot={spot}; cap {CAPS[tag]['runtime'] // 60} min runtime = at most "
          f"${cost_usd(CAPS[tag]['runtime'], instance, region):.2f}")
    return job


def wait(tag: str, poll: int = 60) -> dict[str, Any]:
    state = load_state()
    job = state[tag]["job"]
    sm = _session(state[tag].get("region", REGION)).client("sagemaker")
    last = None
    while True:
        d = sm.describe_training_job(TrainingJobName=job)
        now = (d["TrainingJobStatus"], d.get("SecondaryStatus"))
        if now != last:
            print(f"{datetime.now(UTC):%H:%M:%S} {job}: {now[0]} / {now[1]}", flush=True)
            last = now
        if d["TrainingJobStatus"] in ("Completed", "Failed", "Stopped"):
            break
        time.sleep(poll)
    billable = int(d.get("BillableTimeInSeconds") or 0)
    state[tag].update({"status": d["TrainingJobStatus"], "failure": d.get("FailureReason"),
                       "training_seconds": d.get("TrainingTimeInSeconds"),
                       "billable_seconds": billable,
                       "cost_usd": cost_usd(billable, state[tag].get("instance", INSTANCE),
                                           state[tag].get("region", REGION))})
    save_state(state)
    if d["TrainingJobStatus"] != "Completed":
        raise SystemExit(f"{job} {d['TrainingJobStatus']}: {d.get('FailureReason')}")
    return d


def publish(tag: str, d: dict[str, Any]) -> str:
    """Unpack model.tar.gz, put the adapter under finetune/adapters/reader-<tag>/ in the MUMBAI bucket (where
    vLLM serves it), write the meta JSON."""
    region = load_state()[tag].get("region", REGION)
    src_bucket = REGIONS[region]["bucket"]
    uri = d["ModelArtifacts"]["S3ModelArtifacts"]
    key = uri.split(f"s3://{src_bucket}/", 1)[1]
    raw = _session(region).client("s3").get_object(Bucket=src_bucket, Key=key)["Body"].read()
    s3 = _session(REGION).client("s3")
    meta: dict[str, Any] = {}
    dest = f"{ADAPTER_PREFIX}/reader-{tag}"     # the vLLM box's role reads only this prefix
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
        for m in tar.getmembers():
            if not m.isfile():
                continue
            data = tar.extractfile(m).read()
            name = m.name.lstrip("./")
            if name == "training_meta.json":
                meta = json.loads(data)
                s3.put_object(Bucket=BUCKET, Key=f"{dest}/training_meta.json", Body=data)
            elif name.startswith("adapter/"):
                s3.put_object(Bucket=BUCKET, Key=f"{dest}/{name[len('adapter/'):]}", Body=data)
    state = load_state()
    run = state[tag]
    meta["sagemaker"] = {k: run.get(k) for k in ("job", "status", "training_seconds",
                                                  "billable_seconds", "cost_usd")}
    meta["sagemaker"].update({"instance": run.get("instance", INSTANCE), "spot": run.get("spot", True),
                              "image": image(region), "region": region,
                              "usd_per_hour_on_demand": REGIONS[region]["prices"].get(
                                  run.get("instance", INSTANCE))})
    meta["manifest"] = run["manifest"]
    meta["adapter_s3"] = f"s3://{BUCKET}/{dest}/"
    RESULTS.mkdir(parents=True, exist_ok=True)
    meta.pop("loss_curve_full", None)
    (RESULTS / f"qlora_{tag}_meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    run["adapter_s3"] = meta["adapter_s3"]
    save_state(state)
    print(f"adapter: {meta['adapter_s3']} · val loss {meta.get('val_loss')} · "
          f"{run['training_seconds']} s trained, {run['billable_seconds']} s billable = ${run['cost_usd']}")
    return meta["adapter_s3"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m finetuning.reader.sm_job",
                                 description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=["pilot", "full", "rw", "status", "wait", "publish"])
    ap.add_argument("--tag", help="for wait/publish: pilot or full")
    ap.add_argument("--on-demand", action="store_true", help="no spot (when spot has no capacity)")
    ap.add_argument("--instance", default=INSTANCE)
    ap.add_argument("--region", default=REGION, choices=sorted(REGIONS))
    a = ap.parse_args(argv)
    if a.cmd == "status":
        state = load_state()
        print(json.dumps({k: {x: v.get(x) for x in ("job", "status", "cost_usd", "adapter_s3")}
                          for k, v in state.items() if k != "history"}, indent=1))
        print(f"spent ${spent(state):.2f} of ${SPEND_CAP_USD}")
        return 0
    tag = a.tag if a.cmd in ("wait", "publish") else a.cmd
    if a.cmd in ("pilot", "full", "rw"):
        start(tag, spot=not a.on_demand, instance=a.instance, region=a.region)
    run = load_state()[tag]
    d = wait(tag) if a.cmd != "publish" else _session(run.get("region", REGION)).client(
        "sagemaker").describe_training_job(TrainingJobName=run["job"])
    publish(tag, d)
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
