"""The forecast check: was the month inside the forecast range? One tool call, no model."""

from __future__ import annotations

import json

from agentic_reporting.agents.investigation.lines import Lines, stops
from agentic_reporting.agents.investigation.run import Run
from agentic_reporting.agents.investigation.tasks import Found, Result, Task
from agentic_reporting.agents.investigation.wire import ReviewTarget, WireFinding, WireTable
from agentic_reporting.core import progress


def forecast(run: Run, task: Task) -> Result:
    """Tool-only specialist: no model. Code builds the tool call (``forecast_evidence``: the
    series from the scope, the months of period B), validates it against the tool's contract,
    reads it through the forecast MCP client, and says inside or outside the band, or "not
    comparable" with the reason."""
    from agentic_reporting.agents.investigation.forecast_evidence import EvidenceOptions, expected
    with progress.stage("call_tool"), progress.reporting(None):   # the actuals: SQL by code
        ev = expected(run.scope, run.periods, run.db, run.forecasts,
                      EvidenceOptions(run.completeness, gaps=run.gaps))
    run.board.step(task, f"{ev.tool or 'no tool call'}"
                   + (f" for the {ev.series} series" if ev.series else ""))
    ln = Lines(run.scope.model_copy(update={"unit": "units", "aggregation": "sum"}))
    lines: list[str] = []
    what = f"{'total' if ev.series == 'total' else ev.series} units"
    level = f"{ev.level}% band" if ev.level else "band"     # the config's level, not typed here
    for r in ev.rows:
        if ev.status in ("inside", "outside") and r.actual is not None:
            band = (f" (band {ln.value('p10', r.p10)} to {ln.value('p90', r.p90)})"
                    if r.p10 is not None and r.p90 is not None else "")
            verdict = (r.inside if r.inside is not None else ev.status == "inside")
            lines.append(f"Forecast for {what} in {r.period} (p50): {ln.value('p50', r.p50)}"
                         f"{band}; actual {ln.value('actual', r.actual)}: "
                         f"{'inside' if verdict else 'outside'} the {level}.")
    if ev.status == "not_comparable":
        who = stops(run.gaps, run.periods) or "a source's data stops inside the period"
        lines.append(f"The forecast for {what} cannot be compared with the actual: "
                     + (f"{who}." if run.completeness.incomplete
                        else "the period is not whole months."))
    if ev.status == "no_record":
        lines.append("No forecast record for this scope.")
    status = "nothing" if ev.status == "no_record" else "ok"
    title = "Forecast against actual" + (f" ({ev.series})" if ev.series else "")
    call = f"{ev.tool} {json.dumps(ev.arguments, sort_keys=True)}" if ev.tool else ""
    w = WireFinding(task_id=task.id, agent="forecast", title=title, status=status, lines=lines,
                    table=WireTable(columns=["period", "p10", "p50", "p90", "actual"],
                                    rows=[[r.period, r.p10, r.p50, r.p90, r.actual]
                                          for r in ev.rows]) if ev.rows else None,
                    queries=[call] if call else [], note=ev.note)
    from agentic_reporting.core.demand_review import review_target  # ADR-0036: None while it is off
    if (target := review_target(ev)) is not None:
        w.review_target = ReviewTarget(**target)
    return Result(task.id, "done", found=[Found(wire=w, evidence=ev)],
                  record={"tool": ev.tool, "arguments": ev.arguments, "status": ev.status,
                          "rows": len(ev.rows)})
