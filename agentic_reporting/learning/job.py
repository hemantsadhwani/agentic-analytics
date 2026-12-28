"""What a run of the learning job has in its hands: its stores and models, its files and its money.

The steps themselves are in ``steps.py`` and ``testing.py``. A step's file is written once: the first result
of a step is its result, and a second attempt gets the same one back.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from agentic_reporting.blobs import BlobStore
from agentic_reporting.learning.library import Library
from agentic_reporting.learning.names import LearnedName
from agentic_reporting.learning.policy import Policy
from agentic_reporting.learning.signals import Signals
from agentic_reporting.learning.targets import Vocabulary

_RUN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
JSON = "application/json"


class Rejected(ValueError):
    """The call itself is wrong (no run name, a step out of order). Not retried."""


@dataclass
class Job:
    """What a run needs, built once per process (``handler.job_from_env``)."""

    blobs: BlobStore
    signals: Signals
    vocabulary: Vocabulary
    policy: Policy
    drafter: Any                       # the model that drafts a change
    asker: Any = None                  # the chat's own model, for the paid test; None: skip it
    questions: tuple[str, ...] = ()    # the free test questions
    document_questions: tuple[str, ...] = ()       # those of them that are about a document
    budget: Any = None                 # day_budget: the one dollar cap everybody shares
    clock: Callable[[], float] = lambda: 0.0

    @property
    def library(self) -> Library:
        return Library(self.blobs)


# --- small helpers --------------------------------------------------------------------------------

def path_of(run: str, name: str) -> str:
    if not _RUN.fullmatch(run or ""):
        raise Rejected(f"bad run name {run!r}")
    return f"runs/{run}/{name}.json"


def read(job: Job, run: str, name: str) -> Any | None:
    raw = job.blobs.get(path_of(run, name))
    return json.loads(raw) if raw else None


def need(job: Job, run: str, name: str) -> Any:
    found = read(job, run, name)
    if found is None:
        raise Rejected(f"step '{name}' of run {run} has not finished")
    return found


def write(job: Job, run: str, name: str, body: Any) -> Any:
    """The first result of a step is its result: a second attempt gets the same one back."""
    data = json.dumps(body, indent=1, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return body if job.blobs.put_new(path_of(run, name), data, JSON) else need(job, run, name)


def spend(job: Job, usd: float) -> None:
    if job.budget is not None and usd > 0:
        job.budget.spend(usd)


def cap_of(job: Job) -> float:
    """What this run may spend in all: its own limit, and only a share of what everybody together may
    spend today, so a run never leaves the people without answers."""
    settings = job.policy.settings
    if job.budget is None:
        return settings.max_usd
    return min(settings.max_usd, settings.max_share_of_day * job.budget.status()["usd_cap"])


def may_spend(job: Job, spent: float, cap: float) -> bool:
    return spent < cap and (job.budget is None or job.budget.under_cap())


def dump(names: Iterable[LearnedName]) -> list[dict[str, Any]]:
    return [name.model_dump(mode="json") for name in names]


def names_in(rows: Iterable[dict[str, Any]]) -> list[LearnedName]:
    return [LearnedName.model_validate(row) for row in rows]
