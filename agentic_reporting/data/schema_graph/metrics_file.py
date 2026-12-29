"""The metrics file, ``specs/metrics.yaml``: governed metrics, ambiguous words, dimensions and views."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from agentic_reporting.data.spec import FORBIDDEN

ROOT = Path(__file__).resolve().parents[3]
# The repo's specs/ in a checkout or editable install; ./specs/ when the package is installed elsewhere.
DEFAULT_METRICS = next((p for p in (ROOT / "specs" / "metrics.yaml", Path("specs") / "metrics.yaml")
                        if p.is_file()), ROOT / "specs" / "metrics.yaml")
_FORBIDDEN_RE = re.compile(r"\b(" + "|".join(FORBIDDEN) + r")\b", re.IGNORECASE)


class Metric(BaseModel):
    """One governed metric: an agreed business number, its formula and its owner."""
    model_config = ConfigDict(extra="forbid")

    name: str
    label: str
    table: str
    expression: str
    grain: str
    time_column: str | None = None
    derives_from: list[str] = Field(min_length=1)
    synonyms: list[str] = Field(default_factory=list)
    owner: str
    unit: Literal["usd", "count", "pct"] | None = None
    description: str

    @field_validator("expression")
    @classmethod
    def _expression(cls, v: str) -> str:
        if bad := _FORBIDDEN_RE.search(v):
            raise ValueError(f"forbidden keyword {bad.group(1).upper()} in metric expression")
        if ";" in v or "--" in v:
            raise ValueError("metric expression must be one expression, no ';' or comments")
        return v.strip()


class Ambiguous(BaseModel):
    """A word that names several governed metrics; the bot asks which one is meant."""
    model_config = ConfigDict(extra="forbid")

    phrases: list[str] = Field(min_length=1)
    options: list[str] = Field(min_length=2)
    ask: str


class Dimension(BaseModel):
    """A word a question groups or slices by, and the ONE column it means. A bare
    "category" is the product category, never the promotion category: a governed default,
    decided in review, shown to the user as "Understood as" (source: governed dimension)."""
    model_config = ConfigDict(extra="forbid")

    column: str                                   # table.column
    label: str
    synonyms: list[str] = Field(min_length=1)

    @field_validator("column")
    @classmethod
    def _column(cls, v: str) -> str:
        if "." not in v:
            raise ValueError(f"a dimension column must be table.column: {v!r}")
        return v


class Dataset(BaseModel):
    """A view that joins tables into one shape. A view has no foreign keys: joins are declared."""
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str
    joins: list[tuple[str, str]] = Field(default_factory=list)   # [view.col, dim.key]
    complete_by: str | None = None    # a column of the view: each value has its own last date

    @field_validator("joins")
    @classmethod
    def _joins(cls, v: list[tuple[str, str]]) -> list[tuple[str, str]]:
        for left, right in v:
            if "." not in left or "." not in right:
                raise ValueError(f"a join side must be table.column: {left!r}, {right!r}")
        return v


def _section(path: str | Path, name: str) -> list[dict[str, Any]]:
    """One list of the metrics file; empty when the file does not have it."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return data.get(name, [])


def load_datasets(path: str | Path = DEFAULT_METRICS) -> list[Dataset]:
    """The declared views; raises when a join does not start from its own view."""
    out = [Dataset.model_validate(d) for d in _section(path, "datasets")]
    for d in out:
        if bad := [j[0] for j in d.joins if j[0].split(".", 1)[0] != d.name]:
            raise ValueError(f"dataset {d.name}: a join must start from the dataset, not {bad}")
    return out


def load_ambiguous(path: str | Path = DEFAULT_METRICS) -> list[Ambiguous]:
    """The words that name several metrics, each with its question back."""
    return [Ambiguous.model_validate(a) for a in _section(path, "ambiguous")]


def load_dimensions(path: str | Path = DEFAULT_METRICS) -> list[Dimension]:
    """The governed words to group or slice by."""
    return [Dimension.model_validate(d) for d in _section(path, "dimensions")]


def load_metrics(path: str | Path = DEFAULT_METRICS) -> list[Metric]:
    """The governed metrics; raises on a name used twice."""
    metrics = [Metric.model_validate(m) for m in _section(path, "metrics")]
    names = [m.name for m in metrics]
    if dupes := sorted({n for n in names if names.count(n) > 1}):
        raise ValueError(f"duplicate metric names: {dupes}")
    return metrics
