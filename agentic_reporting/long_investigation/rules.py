"""The limits of one long investigation, and the environment it reads. One place for both.

    rules.load().usd              # 0.05, from skills/investigate-a-change/long.yaml
    rules.enabled()               # LONG_INVESTIGATIONS == "1"
    rules.data_readers()          # the groups that may read the sales data; ["all"] by default
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from agentic_reporting.doc_search import EVERYONE, NOBODY
from agentic_reporting.investigate.playbook import PLAYBOOK, Caps

FILE = PLAYBOOK / "long.yaml"
WAIT_DAYS = 7


class LongRules(BaseModel):
    """``long.yaml``, validated: a wrong file fails when it is loaded."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    usd: float = Field(gt=0, le=1)
    model_calls: int = Field(ge=1, le=500)
    max_rounds: int = Field(ge=1, le=50)
    stale_rounds: int = Field(ge=1, le=10)
    running_hours: float = Field(gt=0, le=48)
    task_seconds: float = Field(gt=0)
    step_seconds: float = Field(gt=0, le=840)
    writer_usd: float = Field(gt=0)
    jobs_per_day: int = Field(ge=1)
    keep_days: int = Field(ge=1)
    past_cases: int = Field(ge=0, le=3)
    case_days: int = Field(ge=1)
    min_similarity: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def _fits(self) -> LongRules:
        if self.writer_usd >= self.usd:
            raise ValueError("writer_usd is part of usd: it must be smaller")
        if self.task_seconds >= self.step_seconds:
            raise ValueError("a task must end before its step does")
        return self

    def caps(self, playbook_caps: Caps, usd: float, model_calls: int) -> Caps:
        """The caps of ONE step: the playbook's, with this job's times and what the step may spend.
        Zero dollars or calls is allowed (``model_copy`` skips the check): then no model is asked."""
        return playbook_caps.model_copy(update={
            "usd": max(0.0, usd), "model_calls": max(0, model_calls),
            "task_seconds": self.task_seconds, "hard_stop_seconds": self.step_seconds,
            "writer_start_seconds": self.step_seconds - 1})


@lru_cache(maxsize=4)
def load(path: Path = FILE) -> LongRules:
    return LongRules.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))


# --- the environment (Terraform: infra/modules/app/long_investigation.tf) ----------------------------

def enabled() -> bool:
    return os.environ.get("LONG_INVESTIGATIONS", "").strip() == "1"


def state_machine() -> str:
    return os.environ.get("LONG_STATE_MACHINE_ARN", "").strip()


def user_pool() -> str:
    return os.environ.get("AUTH_USER_POOL_ID", "").strip()


def wait_days() -> int:
    """How long an answer waits for an approver. Terraform writes the same number into the state
    machine's own time limit."""
    return int(os.environ.get("LONG_WAIT_DAYS") or WAIT_DAYS)


def data_readers() -> list[str]:
    """The groups that may read the sales data: ``SALES_DATA_READERS``, comma separated. Not set:
    everybody signed in, as in the chat. Set but empty of names: nobody."""
    text = os.environ.get("SALES_DATA_READERS")
    if text is None:
        return [EVERYONE]
    return sorted({name.strip() for name in text.split(",") if name.strip()}) or [NOBODY]
