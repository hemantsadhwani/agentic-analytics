"""What the watcher saw: sales outside their forecast range, or a source whose data stops early.

    title_of(RangeMiss(series="Bikes|Germany", month="2013-06", forecast=200, actual=164))
    # "Bikes in Germany sold 18% under forecast in June 2013"

A sighting becomes a case (``records.open_case``). Its title and its facts are made here by code,
from the figures alone; no model takes part.
"""

from __future__ import annotations

import calendar
import re
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

CaseKind = Literal["outside_range", "data_gap"]
Month = Annotated[str, Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]
SEP = "|"                   # a forecast series is ``total``, ``Bikes`` or ``Bikes|Germany``

# How a sentence names a sales region; the others are named as they are ("Germany").
PLACES = {"United Kingdom": "the United Kingdom", "Central": "the central US",
          "Northeast": "the US Northeast", "Northwest": "the US Northwest",
          "Southeast": "the US Southeast", "Southwest": "the US Southwest"}
# A share in a line of the investigation team: "111.8% of the fall", "79.5% of Reseller's fall".
SHARE = re.compile(r"(\d[\d,]*(?:\.\d+)?)% of (?:(the )(?=fall|rise)|(?=[^;()]*'s? (?:fall|rise)))")


class Record(BaseModel):
    """The base of the tower's records: no unknown field, no change after it is made, no NaN."""
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Fact(Record):
    """One figure or name that code worked out, for a title, a ticket or a check to use."""
    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    value: int | float | str
    unit: Literal["units", "usd", "percent", "text"]


class RangeMiss(Record):
    """What the watcher saw: a month whose sales fell outside their forecast range."""
    kind: Literal["outside_range"] = "outside_range"
    series: str = Field(min_length=1, max_length=120)
    month: Month
    forecast: float = Field(ge=0)
    actual: float

    @property
    def against_forecast_pct(self) -> float | None:
        """How far sales were from the FORECAST, in percent of it; None for a forecast of nothing.
        ``forecast_vs_actual`` divides by the actual instead, so its percent does not fit a title."""
        if self.forecast == 0:
            return None
        return round(100 * (self.actual - self.forecast) / self.forecast, 2)

    @property
    def side(self) -> str:
        """Which side of the forecast sales were on."""
        return "under" if self.actual < self.forecast else "over"


class DataGap(Record):
    """What the watcher saw: a sales source whose data stops before the month ends."""
    kind: Literal["data_gap"] = "data_gap"
    source: str = Field(min_length=1, max_length=120)
    month: Month
    last_day: date

    @property
    def series(self) -> str:
        """The place of the source in a case: a gap has a source where a miss has a series."""
        return self.source

    @model_validator(mode="after")
    def _stops_early(self) -> DataGap:
        year, month = map(int, self.month.split("-"))
        if self.last_day >= date(year, month, calendar.monthrange(year, month)[1]):
            raise ValueError("the month is complete: there is no gap")
        return self


Sighting = RangeMiss | DataGap


def month_words(month: str) -> str:
    """``2013-06`` as a person writes it: "June 2013"."""
    return f"{calendar.month_name[int(month[5:])]} {month[:4]}"


def _who_sold(series: str) -> str:
    if series == "total":
        return "All products"
    category, _, region = series.partition(SEP)
    return f"{category} in {PLACES.get(region, region)}" if region else category


def _share_in_words(share: re.Match[str]) -> str:
    """A share over 100% in words; the units stand next to it in the line. The others stay as they are."""
    percent, the = share.groups()
    if float(percent.replace(",", "")) <= 100:
        return share[0]
    return "more than the whole " if the else "more than the whole of "


def plain_line(series: str, month: str, line: str) -> str:
    """A line of the investigation team as a viewer of the case reads it: the series by its name, the month in
    words, and no share over 100%. The team writes its codes: "Forecast for Bikes|Canada units in 2013-06
    (p50)"."""
    who = _who_sold(series)
    named = who.replace("All", "all") if series == "total" else who
    for code, words in (("Total units sold", f"{who}: units sold"),
                        (f"for {series} units in {month} (p50)", f"for {named} in {month_words(month)}"),
                        (f" {series} units in ", " units in "),
                        ("p50 ", "middle ")):
        line = line.replace(code, words)
    return SHARE.sub(_share_in_words, line)


def title_of(sighting: Sighting) -> str:
    """The case in one plain sentence, made by code: "Bikes in Germany sold 18% under forecast ..."."""
    month = month_words(sighting.month)
    if isinstance(sighting, DataGap):
        last_day = f"{sighting.last_day.day} {month_words(sighting.last_day.isoformat()[:7])}"
        return f"{sighting.source} sales data for {month} stops on {last_day}"
    who, gap = _who_sold(sighting.series), sighting.against_forecast_pct
    if gap is None:
        return f"{who} sold {sighting.actual:,.0f} units in {month}, and the forecast was none"
    size = f"{abs(gap):.0f}%" if abs(gap) >= 1 else "less than 1%"
    return f"{who} sold {size} {sighting.side} forecast in {month}"


def facts_of(sighting: Sighting) -> list[Fact]:
    """The figures a case was opened on, so every later step uses the same ones. The percent has no sign,
    its name has the side: the number checker (``check.py``) reads "18% under forecast" as plain 18."""
    if isinstance(sighting, DataGap):
        return [Fact(name="last_day", value=sighting.last_day.isoformat(), unit="text")]
    facts = [Fact(name="forecast_units", value=sighting.forecast, unit="units"),
             Fact(name="actual_units", value=sighting.actual, unit="units")]
    if (gap := sighting.against_forecast_pct) is not None:
        facts.append(Fact(name=f"{sighting.side}_forecast_pct", value=abs(gap), unit="percent"))
    return facts
