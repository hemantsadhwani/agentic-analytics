"""Shared types of a "why did it change" investigation. No logic here, only shapes.

Every number in these types is computed by code (``cuts``, ``completeness``,
``forecast_evidence``); a model may later pick among them and write about them, never make
them. Money and units are plain numbers; rounding happens only where they are shown.

Later steps add the plan, the brief and the findings; they are not defined yet.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field

Grain = Literal["day", "week", "month", "quarter", "year", "custom"]
Relation = Literal["previous_period", "year_earlier", "named"]
Aggregation = Literal["sum", "distinct_count", "ratio"]
CutStatus = Literal["ok", "inconsistent", "empty", "refused"]
EvidenceStatus = Literal["inside", "outside", "not_comparable", "no_record"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Period(_Model):
    """One period, both ends included (ISO dates)."""
    label: str                      # "2013-12-01 to 2013-12-31"
    start: str
    end: str
    grain: Grain


class Periods(_Model):
    """Two periods to compare. ``a`` is always the earlier one."""
    a: Period
    b: Period


class PeriodPair(Periods):
    """The two periods compared, with how the question's words became them."""
    relation: Relation
    understood: str                 # one plain line: which words became which dates, and why


class AskBack(_Model):
    """The question names no period, or names it two ways: ask the user, never guess."""
    reason: Literal["no_period", "ambiguous_period"]
    text: str
    options: list[dict[str, str]] = Field(default_factory=list)   # {"label", "rephrase"}


class ScopeFilter(_Model):
    """A resolved filter, in the shape the product uses (``values.filters_from``)."""
    column: str                     # table.column
    label: str
    values: list[str]
    phrases: list[str] = Field(default_factory=list)
    alternatives: list[str] = Field(default_factory=list)


class Scope(_Model):
    """What is investigated: one governed metric, under fixed filters.

    ``aggregation`` comes from the governed definition (``specs/metrics.yaml``): a percent
    unit is a ratio; ``COUNT(DISTINCT ...)`` is a distinct count; anything else a sum. A
    ratio's parts never add up; a distinct count's parts add up across some cuts only, so the
    sum check decides per cut."""
    metric: str
    metric_label: str
    filters: list[ScopeFilter] = Field(default_factory=list)
    unit: str | None = None
    aggregation: Aggregation = "sum"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def additive(self) -> bool:
        """False for a ratio: its members cannot be summed or given shares of the change."""
        return self.aggregation != "ratio"


class Within(_Model):
    """A drill-down: the cut runs inside one member of another cut (channel = Reseller)."""
    dimension: str                  # a cut name from specs/investigate.yaml
    member: str


class Member(_Model):
    """One member of a cut. ``a`` and ``b`` are its values in the two periods (0 where a
    summable member has no rows; None for a ratio member with no rows). ``share`` is its
    change over the cut's total change, signed; None when the total change is 0 or the
    metric is a ratio."""
    label: str
    a: float | None
    b: float | None
    change: float | None
    share: float | None = None


class Cut(_Model):
    """The metric in two periods, split by one dimension (or not split: ``dimension=None``)."""
    dimension: str | None
    dimension_label: str | None = None
    within: Within | None = None
    total_a: float | None = None
    total_b: float | None = None
    change: float | None = None     # total_b - total_a (percentage points for a ratio)
    change_pct: float | None = None
    members: list[Member] = Field(default_factory=list)
    others: Member | None = None    # the members past the top N, folded into one by code
    status: CutStatus = "ok"
    sql_a: str | None = None
    sql_b: str | None = None
    note: str = ""


class Completeness(_Model):
    """Whether either period runs past (or before) a source's data. ``complete_filter`` keeps
    only the sources complete in both periods (December 2013: internet only), or None."""
    notes: list[str] = Field(default_factory=list)
    incomplete: bool = False
    complete_filter: ScopeFilter | None = None


class ForecastRow(_Model):
    period: str                     # YYYY-MM
    p10: float | None = None
    p50: float | None = None
    p90: float | None = None
    actual: float | None = None
    inside: bool | None = None      # this month's actual inside the band (None: not compared)


class ForecastEvidence(_Model):
    """What the forecast expected for period B, and whether the actual fell in its band.
    ``level``: the band's coverage in percent (80 for p10 to p90), read from the forecasting
    config (``forecast_evidence.band_level``), never typed into a line or a prompt."""
    status: EvidenceStatus
    series: str | None = None       # "total", "Bikes", "Bikes|Northwest"
    level: int | None = None
    rows: list[ForecastRow] = Field(default_factory=list)
    tool: str | None = None
    arguments: dict[str, Any] = Field(default_factory=dict)
    note: str = ""
