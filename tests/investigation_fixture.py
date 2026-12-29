"""One investigation as the wire carries it (``agents/investigation/wire.py``), for the stream and block
tests. The lines are copied from a real run of "Why did total sales fall in December 2013?" on
dev's data (Step B, 15 Dec 2026); the tables are cut down to their first rows. Nothing here is
computed: it only plays the contract.
"""

from __future__ import annotations

from typing import Any

from agentic_reporting.agents.investigation.wire import (
    AGENT_LABEL,
    WireFinding,
    WireInvestigation,
    WireSource,
    WireTable,
    WireTask,
)

Q_DEC = "Why did total sales fall in December 2013?"
SUMMARY = ("Data gap: December 2013 has no reseller data: reseller data ends on 29 November 2013 "
           "(31 of 31 days missing). The periods are not like for like. Like for like (Internet "
           "only): 1,780,920 in November 2013 to 1,874,360 in December 2013, change +93,440 "
           "(+5.2%).")
DATA_NOTES = [
    "December 2013 has no reseller data: reseller data ends on 29 November 2013 (31 of 31 days missing).",
    "November 2013 is missing its last day of reseller data (1 of 30 days); the comparison "
    "keeps the full month.",
]
SQL_A = "SELECT 'Reseller' AS channel, SUM(SalesAmount) FROM FactResellerSales WHERE ..."
SQL_B = "SELECT 'Internet' AS channel, SUM(SalesAmount) FROM FactInternetSales WHERE ..."


def task(tid: str, agent: str, ask: str, status: str = "queued", round_: int = 1,
         steps: list[str] | None = None, ms: int | None = None, note: str = "") -> WireTask:
    return WireTask(id=tid, agent=agent, label=AGENT_LABEL[agent], ask=ask, round=round_,  # type: ignore[arg-type]
                    status=status, steps=steps or [], ms=ms, note=note)  # type: ignore[arg-type]


def by_channel() -> WireFinding:
    return WireFinding(
        task_id="t1", agent="sales", title="Total sales by channel", status="ok",
        lines=["Reseller: 3,416,235 to 0, change -3,416,235, 102.8% of the fall",
               "Internet: 1,780,920 to 1,874,360, change +93,440, moved the other way"],
        table=WireTable(columns=["channel", "2013-11", "2013-12", "change", "share_of_change_pct"],
                        rows=[["Reseller", 3416235, 0, -3416235, 102.8],
                              ["Internet", 1780920, 1874360, 93440, -2.8]]),
        queries=[SQL_A, SQL_B], checked=True)


def forecast() -> WireFinding:
    return WireFinding(
        task_id="t2", agent="forecast", title="Forecast against actual (total)", status="ok",
        lines=["The forecast for total units cannot be compared with the actual: reseller data "
               "stops inside November 2013."],
        queries=["get_forecast(series_id='total', start='2013-12', end='2013-12')"],
        checked=None, note="Forecasts are in units, not Total sales (USD).")


def documents() -> WireFinding:
    return WireFinding(
        task_id="t3", agent="documents", title="Promotions and data notes", status="ok",
        lines=["Data note: Reseller data ends on 29 November 2013."],
        sources=[WireSource(id="data_note:adventureworks:reseller-data-ends-on-29-november-2013",
                            title="AdventureWorks data notes, Reseller data ends on 29 November 2013")],
        queries=["documents: reseller data note December 2013"], checked=True)


ASKS = {"t1": ("sales", "What contributed to the total sales change between the two periods?"),
        "t2": ("forecast", "Was the actual within the forecast range?"),
        "t3": ("documents", "What promotions or data notes were recorded during these two periods?"),
        "t4": ("sales", "Split Reseller by product category")}


def wire(status: str = "done", states: dict[str, str] | None = None,
         findings: list[WireFinding] | None = None, unfinished: list[str] | None = None,
         plan_source: str = "planner", **over: Any) -> WireInvestigation:
    """The run at one moment. ``states``: task id -> status (absent tasks are not planned yet)."""
    states = {"t1": "done", "t2": "done", "t3": "done", "t4": "done"} if states is None else states
    steps = {"t1": ["by channel", "by product category"], "t2": ["get_forecast for the total series"],
             "t3": ["9 promotions or data notes in the two periods"],
             "t4": ["by product category, inside Reseller"]}
    tasks = [task(t, ASKS[t][0], ASKS[t][1], s, 2 if t == "t4" else 1,
                  steps[t] if s in ("running", "done") else [],
                  {"t1": 1195, "t2": 81, "t3": 1866, "t4": 806}[t] if s in ("done", "failed") else None)
             for t, s in states.items()]
    return WireInvestigation(
        id="inv-test-1", status=status, question=Q_DEC,  # type: ignore[arg-type]
        understood=["Total sales (USD): the governed metric total_sales",
                    "'december 2013' read as 2013-12-01 to 2013-12-31 (a calendar month), "
                    "compared with the month before it (2013-11-01 to 2013-11-30)"],
        plan_source=plan_source, tasks=tasks,  # type: ignore[arg-type]
        findings=[by_channel(), forecast(), documents()] if findings is None else findings,
        data_notes=list(DATA_NOTES), unfinished=unfinished or [],
        model_calls=over.pop("model_calls", 9), cost_usd=over.pop("cost_usd", 0.00636),
        ms=over.pop("ms", 7414), **over)


def answer_body(inv: WireInvestigation | None = None, answer_mode: str = "model",
                check_ok: bool = True) -> dict[str, Any]:
    """The body ``/api/ask`` (and the AG-UI final snapshot) is built from, for an investigation."""
    inv = inv or wire()
    return {
        "status": "answered", "question": Q_DEC, "text": SUMMARY, "route": "investigate",
        "answer_mode": answer_mode, "sql": None, "columns": [], "rows": [], "rows_truncated": False,
        "assumptions": ["'december 2013' read as 2013-12-01 to 2013-12-31", *DATA_NOTES],
        "understood": [], "citations": [], "options": [],
        "check": {"ok": check_ok, "numbers_checked": 8, "unsupported": [] if check_ok else ["9"]},
        "metric": {"name": "total_sales", "label": "Total sales (USD)"},
        "time_range": {"start": "2013-12-01", "end": "2013-12-31"}, "compare": None,
        "data_as_of": "2014-01-28", "model": "bedrock-converse/deepseek.v3.2",
        "cost_usd": inv.cost_usd, "latency_ms": 7709, "investigation": inv.model_dump(),
    }
