"""What the demand forecast expected for period B, through the forecast MCP tools. No model.

    ev = expected(scope, Periods(a=may_2013, b=june_2013), db, store,
                  EvidenceOptions(completeness))
    ev.status          # "inside" | "outside" | "not_comparable" | "no_record"

1. **Series.** The scope maps to one forecast series: the total, one product category, or one
   category in one sales territory region (``forecasting.contracts``: the only levels the
   store holds). Anything else (a territory group, a subcategory, one channel's metric, a
   region with no category) has no record, said in a plain note.
2. **Backtest.** If the months of period B are in the store's one-month-ahead backtest,
   ``forecast_vs_actual`` says whether each actual fell inside the band (p10 to p90: an 80%
   band, ``band_level`` reads it from ``forecasting.contracts``).
3. **Forecast.** Else, if they are in the forecast horizon, ``get_forecast`` gives the band and
   the actual units come from the warehouse (``cuts.value`` on ``total_units``). If a source's
   data stops inside the period (``completeness``), the actual is not comparable.
4. Else no record.

The tool arguments are built in code and validated against the tool's input model
(``forecasting.contracts``) before the call. Forecasts are in units: for a sales or orders
question the evidence is about units, and the note says so.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from agentic_reporting.agents.investigation.plan import (
    Completeness,
    ForecastEvidence,
    ForecastRow,
    Period,
    Periods,
    Scope,
)
from agentic_reporting.data.schema_graph import DEFAULT_METRICS

UNIT_METRIC = "total_units"
FORECAST_TABLE = "FactSales"        # forecasts are both channels together
CATEGORY = "DimProductCategory.EnglishProductCategoryName"
REGION = "DimSalesTerritory.SalesTerritoryRegion"


def series_for(s: Scope, table: str) -> tuple[dict[str, Any] | None, str | None, str]:
    """(series arguments, series id, why not). The arguments are None when the scope maps
    to no series in the store."""
    from forecasting.contracts import series_id
    if table != FORECAST_TABLE:
        return None, None, (f"forecasts are made for both channels together; {s.metric_label} "
                            "is one channel, so there is no forecast record for it")
    by = {f.column: f for f in s.filters}
    other = [f.label for c, f in by.items() if c not in (CATEGORY, REGION)]
    many = [f.label for f in by.values() if len(f.values) != 1]
    if other or many:
        return None, None, ("forecasts are made for the total, a product category, or a "
                            "category in one sales territory region; this scope is narrowed by "
                            f"{', '.join(other + many)}, so there is no forecast record for it")
    cat = by[CATEGORY].values[0] if CATEGORY in by else None
    reg = by[REGION].values[0] if REGION in by else None
    if reg and not cat:
        return None, None, ("forecasts by sales territory region exist only inside one product "
                            "category; this scope names a region without a category")
    args: dict[str, Any] = {"level": "category_territory" if reg else "category" if cat
                            else "total"}
    if cat:
        args["category"] = cat
    if reg:
        args["territory"] = reg
    return args, series_id(cat, reg), ""


def months_of(p: Period) -> list[str] | None:
    """The calendar months a period covers whole, or None when it is not whole months."""
    s, e = date.fromisoformat(p.start), date.fromisoformat(p.end)
    if s.day != 1 or (e + timedelta(days=1)).day != 1:
        return None
    out, y, m = [], s.year, s.month
    while (y, m) <= (e.year, e.month):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def month_period(ym: str) -> Period:
    """"2013-06" as a period of whole days."""
    y, m = int(ym[:4]), int(ym[5:])
    end = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).isoformat()
    return Period(label=ym, start=f"{ym}-01", end=end, grain="month")


def _call(name: str, args: dict[str, Any], forecasts: Any) -> dict[str, Any]:
    """One forecast tool call, its arguments checked against the contract first."""
    from forecasting import contracts
    from forecasting.client import call_tool
    model = {"forecast_vs_actual": contracts.ForecastVsActualIn,
             "get_forecast": contracts.GetForecastIn}[name]
    model.model_validate(args)                # raises on a bad argument, before any call
    store = forecasts if isinstance(forecasts, (str, Path)) else getattr(forecasts, "store", None)
    transport = getattr(forecasts, "transport", "inprocess")
    return call_tool(name, args, store=str(store) if store else None, transport=transport)


def band_level() -> int:
    """The band's coverage in percent, from the quantiles the forecasting contract defines
    (``LOWER_Q`` 0.10 and ``UPPER_Q`` 0.90: 80). Every line that names the band's level says
    this number, so the number check knows it. Read from ``forecasting.contracts``, not
    ``forecasting.config``: the deployed image holds only the forecasting read side
    (``infra/build_chat_lambda.READ_SIDE``), and the pipeline's config is not in it."""
    from forecasting import contracts
    return round(100 * (contracts.UPPER_Q - contracts.LOWER_Q))


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def not_comparable_note(s: Scope, gaps: list[Any] | None) -> str:
    """One plain sentence: forecasts are in units (for a money metric), and the actual cannot
    be compared because a source's data stops inside the compared periods (``run.Gap``s)."""
    from agentic_reporting.agents.investigation.lines import day
    stops = {}
    for g in gaps or []:
        if g.last and g.source:
            stops.setdefault(g.source.lower(), g.last)
    who = (" and ".join(f"{src} data stops on {day(last)}" for src, last in sorted(stops.items()))
           if stops else "a source's data stops")
    head = ("The actual" if s.metric == UNIT_METRIC else
            f"Forecasts are in units, not {s.metric_label}, and the actual")
    return f"{head} cannot be compared with the forecast: {who}, inside the compared periods."


@dataclass(frozen=True)
class EvidenceOptions:
    """What else the forecast check reads: whether a source's data stops inside the periods
    (``completeness``), the run's data gaps (for the plain "not comparable" note), and the
    metrics file."""
    completeness: Completeness | None = None
    gaps: list[Any] | None = None
    metrics_path: str | Path = DEFAULT_METRICS


def expected(s: Scope, periods: Periods, db: str | Path, forecasts: Any,
             options: EvidenceOptions | None = None) -> ForecastEvidence:
    """The forecast evidence for period B (``periods.b``). ``forecasts``: the store path, a
    ``forecast_chat.Forecasts`` (its store and transport), or None (no store set up)."""
    options = options or EvidenceOptions()
    period_b = periods.b
    completeness, gaps, metrics_path = options.completeness, options.gaps, options.metrics_path
    from agentic_reporting.agents.sales_chat.chat import knowledge
    g, _ = knowledge(db, metrics_path)
    units_note = ("" if s.metric == UNIT_METRIC else
                  f"Forecasts are in units, not {s.metric_label}: this evidence is about units "
                  "sold in the same scope. ")
    if forecasts is None:
        return ForecastEvidence(status="no_record", note="no forecast store is set up here")
    series, sid, why = series_for(s, g.nodes[f"metric:{s.metric}"]["table"])
    if series is None:
        return ForecastEvidence(status="no_record", note=why)
    months = months_of(period_b)
    if months is None:
        return ForecastEvidence(status="not_comparable", series=sid, note=units_note + (
            f"{period_b.label} is not whole calendar months; forecasts are monthly."))

    level = band_level()
    args = {**series, "from_period": months[0], "to_period": months[-1]}
    res = _call("forecast_vs_actual", args, forecasts)
    if res["status"] in ("unknown_series", "too_short"):
        return ForecastEvidence(status="no_record", series=sid, tool="forecast_vs_actual",
                                arguments=args, level=level, note=units_note + (
                                    f"The forecast store answered {res['status']} for {sid}."))
    rows = [dict(zip(res["columns"], r, strict=True)) for r in res["rows"]]
    rows = [r for r in rows if r["series_id"] == sid]
    if res["status"] == "ok" and sorted(r["period"] for r in rows) == months:
        inside = all(r["inside_interval"] == "yes" for r in rows)
        out = [r["period"] for r in rows if r["inside_interval"] != "yes"]
        return ForecastEvidence(
            status="inside" if inside else "outside", series=sid, tool="forecast_vs_actual",
            arguments=args, level=level,
            rows=[ForecastRow(period=r["period"], p50=_num(r["forecast_p50"]),
                              actual=_num(r["actual"]), inside=r["inside_interval"] == "yes")
                  for r in rows],
            note=units_note + f"One-month-ahead backtest forecast; the band is the {level}% "
                 "interval (p10 to p90). The tool returns the p50 and whether the actual fell "
                 "inside the band, not the band's ends. "
                 + ("Every month was inside." if inside else
                    f"Outside the band: {', '.join(out)}."))

    fargs = {**series, "horizon_months": 3}
    fres = _call("get_forecast", fargs, forecasts)
    frows = [dict(zip(fres["columns"], r, strict=True)) for r in fres["rows"]]
    frows = sorted((r for r in frows if r["series_id"] == sid and r["period"] in months),
                   key=lambda r: r["period"])
    if fres["status"] != "ok" or [r["period"] for r in frows] != months:
        return ForecastEvidence(status="no_record", series=sid, level=level, note=units_note + (
            f"The store has no backtest record and no forecast for {', '.join(months)}."))
    band = [ForecastRow(period=r["period"], p10=_num(r["p10"]), p50=_num(r["p50"]),
                        p90=_num(r["p90"])) for r in frows]
    if completeness is not None and completeness.incomplete:
        return ForecastEvidence(status="not_comparable", series=sid, rows=band,
                                tool="get_forecast", arguments=fargs, level=level,
                                note=not_comparable_note(s, gaps))
    from agentic_reporting.agents.investigation.cuts import value
    from agentic_reporting.agents.investigation.dims import scope
    units = scope(db, UNIT_METRIC, s.filters, metrics_path)
    out_rows, outside = [], []
    for r in band:
        actual = value(units, month_period(r.period), db, metrics_path=metrics_path)
        ok = (actual is not None and r.p10 is not None and r.p90 is not None
              and r.p10 <= actual <= r.p90)
        out_rows.append(r.model_copy(update={"actual": actual, "inside": ok}))
        if not ok:
            outside.append(r.period)
    return ForecastEvidence(
        status="outside" if outside else "inside", series=sid, rows=out_rows,
        tool="get_forecast", arguments=fargs, level=level,
        note=units_note + f"Forecast band p10 to p90 ({level}%) from the store; actual units from the "
             "warehouse. " + (f"Outside the band: {', '.join(outside)}." if outside
                              else "Every month was inside."))
