"""The records of the improvement team, in the order in which they are made.

    Group -> Diagnosis -> (file in S3) -> FailingTest -> Fix -> GateResult -> Note

``Diagnosis`` is the only record that crosses from AWS, where users' traces are read, to GitHub Actions,
where the repository is written. So it holds ids and codes from fixed lists, and two short texts that a
model wrote. ``plain_words`` checks those texts each time a record is made or read.
"""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from agentic_reporting.agents.improvement.cases import Case
from agentic_reporting.core.feedback_record import REASONS, Name, Prompt, Signal
from agentic_reporting.core.prompt_guard import find_order

MAX_DESCRIPTION = 300
MAX_GROUP_NAME = 60
KEEP_TRACES = 5

# What can be wrong. ``not_in_files``: no prompt and no spec explains it, so it is only reported.
FaultClass = Literal["rule_missing", "rule_wrong", "rules_clash", "example_wrong", "limit_wrong",
                     "wording_unclear", "spec_wrong", "not_in_files"]

_QUOTES = re.compile("[\"`\u201c\u201d\u201e\u00ab\u00bb\u2039\u203a]")
_SINGLE_QUOTED = re.compile(r"(?<!\w)['\u2018][^'\u2018\u2019]+['\u2019](?!\w)")
_CONTACT = re.compile(r"@|https?:|www\.|\d{7,}")


def plain_words(text: str) -> str:
    """``text`` when it is one line with no quoted words, no address and no order to a model."""
    if "\n" in text or "\r" in text:
        raise ValueError("must be one line")
    if _QUOTES.search(text) or _SINGLE_QUOTED.search(text):
        raise ValueError("must not quote anything: say it in your own words, without quotation marks")
    if _CONTACT.search(text):
        raise ValueError("must not hold an address, a link or a long number")
    if find_order(text):
        raise ValueError("reads like an order to a model")
    return text


Description = Annotated[str, Field(min_length=1, max_length=MAX_DESCRIPTION), AfterValidator(plain_words)]
GroupName = Annotated[str, Field(min_length=1, max_length=MAX_GROUP_NAME), AfterValidator(plain_words)]
FilePath = Annotated[str, Field(pattern=r"^[a-z][A-Za-z0-9_./-]*\.(md|yaml)$", max_length=200)]
Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{8,64}$")]


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Group(_Record):
    """Failures of one agent that have the same signal, reason and prompt."""

    id: str = Field(pattern=r"^g-[0-9a-f]{12}$")
    agent: Name
    signal: Signal
    reason: str | None = None
    prompt: Prompt | None = None
    count: int = Field(gt=0)
    trace_ids: tuple[Name, ...] = Field(default=(), max_length=KEEP_TRACES)
    name: GroupName

    @model_validator(mode="after")
    def _reason_is_known(self) -> Group:
        if self.reason is not None and self.reason not in REASONS[self.signal]:
            raise ValueError(f"unknown reason for the signal {self.signal}")
        return self


class Diagnosis(_Record):
    """What is wrong and in which file: the only thing that leaves AWS for the repository's side."""

    id: str = Field(pattern=r"^d-[0-9a-f]{12}$")
    at: AwareDatetime
    release: Name
    group: Group
    fault: FaultClass
    file: FilePath | None = None
    file_hash: Hash | None = None
    description: Description
    model: Name

    @model_validator(mode="after")
    def _names_a_file(self) -> Diagnosis:
        given = (self.file is not None, self.file_hash is not None)
        if self.fault == "not_in_files" and any(given):
            raise ValueError("a fault outside the files names no file")
        if self.fault != "not_in_files" and not all(given):
            raise ValueError("a fault in a file names the file and its hash")
        return self


class FailingTest(_Record):
    """A new test case, and why it fails today: the proof that there is something to repair."""

    diagnosis_id: str
    case: Case
    why: Description
    fails_today: tuple[str, ...] = Field(min_length=1)


class Edit(_Record):
    """One change in a file: ``find`` stands there exactly once, and ``replace`` takes its place."""

    find: str = Field(min_length=1, max_length=4000)
    replace: str = Field(max_length=4000)


class Fix(_Record):
    """A change of one prompt file or one spec file."""

    diagnosis_id: str
    file: FilePath
    edits: tuple[Edit, ...] = Field(min_length=1, max_length=3)
    why: Description


class SetScore(_Record):
    """How many cases of one set passed before the fix and after it."""

    cases: int
    before: int
    after: int
    lost: int = Field(ge=0, description="cases that passed before and fail now")


class GateResult(_Record):
    """What code measured before and after a fix, and every reason to refuse it."""

    new_test_passes: bool
    known: SetScore
    hidden: SetScore
    cost_change_pct: float
    seconds_change_pct: float
    refused_for: tuple[str, ...] = ()

    @property
    def passed(self) -> bool:
        """True when nothing speaks against the fix."""
        return not self.refused_for


class Note(_Record):
    """What became of one diagnosis: what a person reads in the pull request and on the Quality screen."""

    diagnosis: Diagnosis
    outcome: Literal["proposed", "dropped"]
    why: str = Field(max_length=400)
    test: FailingTest | None = None
    fix: Fix | None = None
    gate: GateResult | None = None
