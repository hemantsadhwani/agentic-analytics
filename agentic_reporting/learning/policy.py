"""What the loop may learn and how fast: ``specs/learning.yaml``, read once and checked."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from agentic_reporting.learning.words import CapitalNouns, word_key

DEFAULT_POLICY = Path(__file__).resolve().parents[2] / "specs" / "learning.yaml"


class Settings(BaseModel):
    """The numbers in the file's ``settings:`` block; what each one means is written there."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    min_people: int = Field(ge=2)
    agreement: float = Field(gt=0.5, le=1)
    min_people_a_spelling: int = Field(ge=1)
    trial_steps: tuple[int, ...] = Field(min_length=1)
    trial_people: int = Field(ge=1)
    country_people: int = Field(ge=2)
    everywhere_countries: int = Field(ge=2)
    everywhere_people: int = Field(ge=2)
    max_corrected: float = Field(ge=0, le=1)
    min_objectors: int = Field(ge=2)
    max_words: int = Field(ge=1)
    paid_questions: int = Field(ge=0)
    max_usd: float = Field(gt=0)
    max_share_of_day: float = Field(gt=0, le=1)


class Policy(BaseModel):
    """The settings and the lists. Every word in a list is kept as its key (``words.word_key``)."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    settings: Settings
    country_column: str
    owner_decides_names_of: frozenset[str]
    suggestions_teach: frozenset[str]
    formula_words: frozenset[str]
    other_measures: frozenset[str]
    never_words: frozenset[str]
    first_names: frozenset[str]
    capital_nouns: CapitalNouns


WORD_LISTS = ("formula_words", "other_measures", "never_words", "first_names")


@lru_cache(maxsize=4)
def load_policy(path: Path = DEFAULT_POLICY) -> Policy:
    """The policy file. A missing list or an unknown setting is an error, never a silent default."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    for name in WORD_LISTS:
        data[name] = {word_key(str(word)) for word in data[name]}
    return Policy.model_validate(data)
