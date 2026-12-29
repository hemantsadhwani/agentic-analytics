"""The forecasting pipeline as a Lambda function (container image): S3 in, pipeline, S3 out.

    event {}                                        the monthly schedule: every model, all data
    event {"check": "imports"}                      every deploy: load the pipeline, run nothing
    event {"as_of": "2013-11", "models": "baselines"}   a run by hand (both keys optional)

Environment (set by Terraform, ``infra/modules/app/pipeline.tf``):

    ARTIFACTS_BUCKET   the artifacts bucket (required)
    DATA_KEY           the warehouse file          default data/adventureworks.sqlite
    FORECAST_PREFIX    where the outputs go        default forecast/
    WORK_DIR           scratch space in /tmp       default /tmp/pipeline
    GIT_COMMIT         the code's commit, baked into the image at build time (pipeline.git_commit)
    MLFLOW_TRACKING_URI  optional: a SageMaker MLflow App ARN. Set: MLflow logs there, and
                       steps 2 and 4 skip mlflow.db. Unset: the SQLite file in S3, as below.

Steps:

1. Download the warehouse to ``/tmp`` (Lambda's only writable disk).
2. Restore the last run's MLflow file, if there is one, so the registry's version numbers
   keep counting up from run to run instead of starting at 1 every time.
3. Run the pipeline exactly as on a laptop (``pipeline.run``), outputs in ``/tmp``.
4. Upload, **the store last**: the model card, the manifest, the metrics CSV, the MLflow
   file, then ``forecast_store.sqlite``.

Why the store last? Readers (the chat Lambda) look only at the store. Once they can see a
new store, everything else from the same run is already there. The other order could show
a new store beside an old model card.

Why no "write to a temporary key, then copy"? An S3 PUT of one object is atomic: a reader
gets the old object or the new one, never half of one, and since December 2020 S3 reads
are strongly consistent after a write. A copy step would add a request and nothing else.
What S3 does NOT give is an atomic change of several objects; the order above handles that.

The return value (shown by ``aws lambda invoke``) is the gate's decision and the keys written.
"""

from __future__ import annotations

import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from agentic_reporting.core import jsonlines
from agentic_reporting.data.warehouse_write import Readers
from forecasting.remote_store import MISSING, error_code

# Upload order matters: the store is LAST (see the module docstring).
UPLOAD_ORDER = ("model_card.md", "manifest.json", "backtest_metrics.csv", "mlflow.db",
                "forecast_store.sqlite")
CONTENT_TYPES = {".md": "text/markdown; charset=utf-8", ".json": "application/json",
                 ".csv": "text/csv; charset=utf-8"}
CHUNK = 1 << 20


@dataclass(frozen=True)
class S3Folder:
    """Where the outputs go: a bucket and a key prefix ending in ``/``."""

    bucket: str
    prefix: str


def log(rec: dict[str, Any]) -> None:
    jsonlines.emit({"event": "pipeline", **rec})


def settings() -> dict[str, str]:
    bucket = os.environ.get("ARTIFACTS_BUCKET")
    if not bucket:
        raise RuntimeError("ARTIFACTS_BUCKET is not set")
    prefix = os.environ.get("FORECAST_PREFIX", "forecast/")
    return {"bucket": bucket, "data_key": os.environ.get("DATA_KEY", "data/adventureworks.sqlite"),
            "prefix": prefix if prefix.endswith("/") else prefix + "/",
            "work": os.environ.get("WORK_DIR", "/tmp/pipeline")}


def download(client: Any, bucket: str, key: str, path: Path) -> bool:
    """GET one object to ``path``. False if there is no such object (any other error raises)."""
    try:
        obj = client.get_object(Bucket=bucket, Key=key)
    except Exception as exc:
        if error_code(exc) in MISSING:
            return False
        raise
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        for chunk in iter(lambda: obj["Body"].read(CHUNK), b""):
            fh.write(chunk)
    return True


def upload_outputs(client: Any, out: Path, folder: S3Folder, run_id: str,
                   names: tuple[str, ...] = UPLOAD_ORDER) -> list[str]:
    """PUT the outputs that exist, in ``names`` order. The store must exist."""
    if not (out / "forecast_store.sqlite").is_file():
        raise RuntimeError(f"the pipeline wrote no store in {out}")
    keys = []
    for name in names:
        path = out / name
        if not path.is_file():
            continue                       # manifest and mlflow.db exist only when tracking is on
        key = folder.prefix + name
        client.put_object(Bucket=folder.bucket, Key=key, Body=path.read_bytes(),
                          ContentType=CONTENT_TYPES.get(path.suffix, "application/octet-stream"),
                          Metadata={"run-id": run_id})
        keys.append(key)
        log({"status": "uploaded", "key": key, "bytes": path.stat().st_size})
    return keys


def publish_store(store_file: Path, run_id: str) -> None:
    """With a warehouse (ADR-0050), the numbers go there and the file only names the run."""
    url = os.environ.get("SALES_WAREHOUSE_OWNER_URL")
    if not url:
        return
    from forecasting.warehouse_store import publish
    schema = publish(store_file, run_id, url, Readers(os.environ["SALES_READER"]))
    log({"status": "in_the_warehouse", "schema": schema})


# Everything a monthly run loads, including the model libraries that models.py imports only
# when a model runs. The last three are the sales warehouse's (ADR-0050): they load only when it is on, and
# the sales pipeline runs this image too. On 28 Dec 2026 its first load found no driver here.
CHECK_IMPORTS = ("forecasting.pipeline", "forecasting.registry", "statsforecast",
                 "statsforecast.models", "lightgbm", "mlforecast",
                 "psycopg", "certifi", "agentic_reporting.data.postgres_sql")


def check_imports() -> dict[str, Any]:
    """Event ``{"check": "imports"}``: load the whole pipeline and stop. No S3, no model run.

    Every deploy sends it (deploy.yml, promote.yml). The schedule is the only other caller of
    this image's own command, so an image that cannot start used to show only on the 1st of a
    month: on 16 Dec 2026 the image's files were readable by root alone and nothing had run."""
    import importlib
    started = time.perf_counter()
    for name in CHECK_IMPORTS:
        importlib.import_module(name)
    out = {"ok": True, "check": "imports", "modules": list(CHECK_IMPORTS),
           "git_commit": os.environ.get("GIT_COMMIT", "unknown"),
           "seconds": round(time.perf_counter() - started, 2)}
    log({"status": "imports_ok", **out})
    return out


def handler(event: dict[str, Any] | None, context: Any = None, *, client: Any = None,
            run: Any = None) -> dict[str, Any]:
    """Lambda entry point. ``client`` and ``run`` are for tests (a stub S3, a fake pipeline)."""
    event = event or {}
    if event.get("check") == "imports":
        return check_imports()
    cfg = settings()
    if client is None:
        import boto3
        client = boto3.client("s3")
    from forecasting.pipeline import RunOptions
    if run is None:
        from forecasting.pipeline import run
    work = Path(cfg["work"])
    db, out = work / "adventureworks.sqlite", work / "out"
    out.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    if not download(client, cfg["bucket"], cfg["data_key"], db):
        raise RuntimeError(f"no warehouse at s3://{cfg['bucket']}/{cfg['data_key']}; upload it first")
    # A remote MLflow server keeps the history itself: no SQLite file to restore or upload.
    remote = bool(os.environ.get("MLFLOW_TRACKING_URI", "").strip())
    names = tuple(n for n in UPLOAD_ORDER if not (remote and n == "mlflow.db"))
    restored = (not remote) and download(client, cfg["bucket"], cfg["prefix"] + "mlflow.db",
                                         out / "mlflow.db")
    log({"status": "inputs_ready", "warehouse_bytes": db.stat().st_size,
         "mlflow": "remote" if remote else "s3-sqlite", "mlflow_restored": restored})
    options = RunOptions(as_of=event.get("as_of"), which=event.get("models", "all"), track=True,
                         quiet=True)
    result = run(db, out, options)
    info, decision = result["run"], result["decision"]
    publish_store(out / "forecast_store.sqlite", info["run_id"])
    keys = upload_outputs(client, out, S3Folder(cfg["bucket"], cfg["prefix"]), info["run_id"], names)
    summary = {"run_id": info["run_id"], "trained_through": info["trained_through"],
               "git_commit": info["git_commit"], "model_version": info["model_version"],
               "gate": asdict(decision), "uploaded": keys,
               "seconds": round(time.perf_counter() - started, 1)}
    log({"status": "done", **summary})
    return summary
