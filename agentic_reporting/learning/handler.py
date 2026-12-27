"""The learning job in the cloud: one Lambda, one step per call. The state machine picks the step.

    {"step": "group" | "propose" | "route" | "test" | "release", "run": "<the execution's name>"}
    {"check": "imports"}                         every deploy: load everything, run nothing

Environment (set by Terraform, ``infra/modules/app/learning.tf``):

    LEARNING_STORE           s3://<artifacts bucket>/learning   the versions, the runs, the owner's files
    STATE_TABLE              the table with the records people made (read only)
    ARTIFACTS_BUCKET         the warehouse file lives there     (DATA_KEY, default data/adventureworks.sqlite)
    LEARNING_TEST_QUESTIONS  the folder with the open golden questions, inside the image
    LEARNING_DRAFT_MODEL     the model that drafts a change     default deepseek.v3.2
    LLM_MODEL                the chat's own model, for the questions of the paid test
    EMBEDDER                 titan                              says which words are near each other
    BUDGET_TABLE             the one dollar cap a day that everything shares

**Errors are names.** The state machine retries or stops by the exception's class name: ``Rejected``
is never retried; ``Superseded`` (somebody released or rolled back meanwhile) ends the run without a
release, and next month's run reads every record again. Any other step can be repeated at any time.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from agentic_reporting import jsonlines
from agentic_reporting.learning.steps import STEPS, Job, Rejected, run_step

DRAFT_MODEL = "deepseek.v3.2"
CHECK_IMPORTS = ("agentic_reporting.chat", "agentic_reporting.learning.regression",
                 "agentic_reporting.learning.proposer", "agentic_reporting.providers.router")

_JOB: Job | None = None


def log(record: dict[str, Any]) -> None:
    jsonlines.emit({"event": "learning", **record})


def check_imports() -> dict[str, Any]:
    """Load every module and read every test question: proof that the image can run the job."""
    import importlib

    from agentic_reporting.learning.regression import open_questions
    for name in CHECK_IMPORTS:
        importlib.import_module(name)
    return {"ok": True, "check": "imports", "modules": list(CHECK_IMPORTS),
            "test_questions": len(open_questions())}


def _warehouse() -> Path:
    """The warehouse file: ``LEARNING_DB`` on a laptop, a copy in /tmp in the cloud."""
    bucket = os.environ.get("ARTIFACTS_BUCKET")
    if not bucket:
        return Path(os.environ.get("LEARNING_DB", "samples/adventureworks.sqlite"))
    key = os.environ.get("DATA_KEY", "data/adventureworks.sqlite")
    path = Path(os.environ.get("LEARNING_WORK", "/tmp/learning")) / Path(key).name
    if not path.exists():
        import boto3
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        boto3.client("s3").download_file(bucket, key, str(part))
        os.replace(part, path)
    return path


def job_from_env() -> Job:
    """Everything a run needs, from the environment."""
    from agentic_reporting.day_budget import budget_from_env
    from agentic_reporting.embeddings import get_embedder
    from agentic_reporting.learning.learner import library_from_env
    from agentic_reporting.learning.policy import load_policy
    from agentic_reporting.learning.regression import DOCUMENT_FILES, open_questions
    from agentic_reporting.learning.signals import Signals
    from agentic_reporting.learning.targets import vocabulary_of
    from agentic_reporting.providers.router import get_provider
    from agentic_reporting.store import open_store
    table = os.environ.get("STATE_TABLE")
    drafter = os.environ.get("LEARNING_DRAFT_MODEL") or DRAFT_MODEL
    return Job(blobs=library_from_env().blobs,
               signals=Signals(open_store(f"dynamodb://{table}" if table else None)),
               vocabulary=vocabulary_of(_warehouse()), policy=load_policy(),
               embedder=get_embedder(os.environ.get("EMBEDDER") or "titan"),
               drafter=get_provider("bedrock-converse", drafter),
               asker=get_provider("bedrock-converse", os.environ.get("LLM_MODEL") or None),
               questions=tuple(open_questions()),
               document_questions=tuple(open_questions(only=DOCUMENT_FILES)),
               budget=budget_from_env(), clock=time.time)


def _job(job: Job | None) -> Job:
    """The given job, else this process's own, built from the environment once."""
    global _JOB
    if job is not None:
        return job
    if _JOB is None:
        _JOB = job_from_env()
    return _JOB


def handler(event: dict[str, Any] | None, context: Any = None, *, job: Job | None = None) -> dict[str, Any]:
    event = event or {}
    if event.get("check") == "imports":
        return check_imports()
    step, run = str(event.get("step")), str(event.get("run") or "")
    if step not in STEPS:
        raise Rejected(f"unknown step {step!r}; one of {', '.join(STEPS)}")
    try:
        state = run_step(_job(job), step, run)
    except Exception as error:
        log({"step": step, "run": run, "status": "error", "error": type(error).__name__,
             "message": str(error)[:300]})
        raise
    log({"step": step, "status": "ok", **state})
    return state
