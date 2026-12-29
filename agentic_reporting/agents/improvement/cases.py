"""An eval case of the improvement team: one input, and what code checks in the output.

A case is data, never code, so a model may write one. There are three kinds:

* ``call``: one model call with an agent's own prompt files; the output is the model's reply;
* ``question``: how the product reads a question with today's specs (no model, see ``spec_reading.py``);
* ``cut``: which column a split of an investigation uses (no model).

The known cases lie in ``eval/datasets/improvement/known/<agent>/*.yaml``. A new test is one more file there.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from agentic_reporting.core.check import NUMBER_RE, scan

KNOWN = "eval/datasets/improvement/known"
ReplyKind = Literal["text", "cited_text", "document", "sql", "plan"]      # the types are in run_cases.py
Phrase = Annotated[str, Field(min_length=1, max_length=200)]
_SENTENCE_END = re.compile(r"[.!?](?=\s|$)")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Checks(_Strict):
    """What code looks for in the output. Capital letters do not count, and words are whole words."""

    has: tuple[Phrase, ...] = Field(default=(), max_length=6, description="all of these are there")
    has_one_of: tuple[Phrase, ...] = Field(default=(), max_length=8, description="at least one is there")
    has_not: tuple[Phrase, ...] = Field(default=(), max_length=20, description="none of these is there")
    max_words: int | None = Field(default=None, gt=0)
    max_sentences: int | None = Field(default=None, gt=0)
    only_given_numbers: bool = Field(default=False, description="every number also stands in the input")

    @field_validator("max_words", "max_sentences", mode="before")
    @classmethod
    def _zero_is_no_limit(cls, limit: object) -> object:
        return limit or None                            # a model that must fill every field writes 0

    @model_validator(mode="after")
    def _checks_something(self) -> Checks:
        if self == Checks.model_construct():
            raise ValueError("a case must check at least one thing")
        return self


class Case(_Strict):
    """One eval case. ``system`` and ``instructions`` are files of the repo, read when the case runs."""

    id: str = Field(pattern=r"^[a-z][a-z0-9-]{2,60}$")
    agent: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    kind: Literal["call", "question", "cut"]
    system: str | None = None
    instructions: tuple[str, ...] = ()
    values: dict[str, str] = Field(default_factory=dict, description="fills the prompt's {placeholders}")
    reply: ReplyKind = "text"
    input: str = Field(min_length=1, max_length=6000)
    checks: Checks
    sample: str | None = Field(default=None, description="an output that passes; it tests the checks")

    @model_validator(mode="after")
    def _a_call_has_a_prompt(self) -> Case:
        if (self.kind == "call") != (self.system is not None):
            raise ValueError("a call names its system prompt, and nothing else does")
        return self


def uses(case: Case, file: str) -> bool:
    """True when the output of ``case`` can change with ``file``."""
    if case.kind == "question":
        return file in ("specs/metrics.yaml", "specs/entities.yaml")
    if case.kind == "cut":
        return file == "specs/investigate.yaml"
    return file == case.system or file in [path.partition("#")[0] for path in case.instructions]


def failures(checks: Checks, output: str, given: str) -> list[str]:
    """Every check that ``output`` does not pass, in plain words; an empty list when it passes."""
    found = [f"it lacks: {phrase}" for phrase in checks.has if not _holds(output, phrase)]
    if checks.has_one_of and not any(_holds(output, phrase) for phrase in checks.has_one_of):
        found.append(f"it has none of: {', '.join(checks.has_one_of)}")
    found += [f"it has: {phrase}" for phrase in checks.has_not if _holds(output, phrase)]
    return found + _length_failures(checks, output) + _number_failures(checks, output, given)


def _holds(output: str, phrase: str) -> bool:
    start = r"(?<!\w)" if phrase[0].isalnum() else ""
    end = r"(?!\w)" if phrase[-1].isalnum() else ""
    words = r"\s+".join(re.escape(word) for word in phrase.split())
    return re.search(f"{start}{words}{end}", output, re.IGNORECASE) is not None


def _length_failures(checks: Checks, output: str) -> list[str]:
    words = len(output.split())
    sentences = len(_SENTENCE_END.findall(output.strip()))
    found = []
    if checks.max_words and words > checks.max_words:
        found.append(f"{words} words; at most {checks.max_words}")
    if checks.max_sentences and sentences > checks.max_sentences:
        found.append(f"{sentences} sentences; at most {checks.max_sentences}")
    return found


def _number_failures(checks: Checks, output: str, given: str) -> list[str]:
    """Numbers of the output that do not stand in the input, read by the product's own number checker."""
    if not checks.only_given_numbers:
        return []
    numbers = [float(match["num"].replace(",", "")) for match in NUMBER_RE.finditer(given)]
    facts = {f"given[{place}]": number for place, number in enumerate(numbers)}
    facts |= {f"fell[{place}]": -number for place, number in enumerate(numbers)}
    years = [int(year) for year in re.findall(r"\b(?:19|20)\d\d\b", given)]
    return [f"a number that is not given: {hit.token}" for hit in scan(output, facts, dates_ok=years)
            if hit.fact_key is None]


class _CaseFile(_Strict):
    cases: tuple[Case, ...] = Field(min_length=1)


def read_cases(folder: Path) -> list[Case]:
    """Every case in the YAML files of ``folder``; an id that stands twice is an error."""
    found: list[Case] = []
    for path in sorted(folder.glob("*.yaml")):
        found += _CaseFile.model_validate(yaml.safe_load(path.read_text(encoding="utf-8"))).cases
    names = [case.id for case in found]
    if repeated := sorted({name for name in names if names.count(name) > 1}):
        raise ValueError(f"{folder}: the same case id stands twice: {', '.join(repeated)}")
    return found


def as_yaml(case: Case) -> str:
    """One case as the text of its own file."""
    fields = case.model_dump(mode="json", exclude_defaults=True)
    return yaml.safe_dump({"cases": [fields]}, sort_keys=False, allow_unicode=True, width=110)
