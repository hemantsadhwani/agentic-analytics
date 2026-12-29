"""One split as a finding: its title, its lines and its table, all written by code."""

from __future__ import annotations

from agentic_reporting.agents.investigation.lines import Lines, nice, plain_label, table_value
from agentic_reporting.agents.investigation.plan import Cut
from agentic_reporting.agents.investigation.run import Run
from agentic_reporting.agents.investigation.tasks import Found, Task
from agentic_reporting.agents.investigation.wire import WireFinding, WireTable

SHOWN = 5                    # members written as lines per cut (the table shows all)


def cut_title(run: Run, cut: Cut) -> str:
    """"Total sales by country, inside Bikes"."""
    t = plain_label(run.scope.metric_label)
    t += f" by {cut.dimension_label or cut.dimension}" if cut.dimension else ""
    if cut.within is not None:
        t += f", inside {cut.within.member}"
    return t


def cut_finding(run: Run, task: Task, cut: Cut) -> Found:
    """A cut as a finding: lines and table written by code from the cut's numbers."""
    ln = Lines(run.scope)
    status = {"ok": "ok", "inconsistent": "unchecked", "refused": "failed",
              "empty": "nothing"}[cut.status]
    lines: list[str] = []
    if cut.status == "ok":
        if cut.within is not None:
            lines.append(f"Inside {cut.within.member}: {ln.value('a', cut.total_a)} to "
                         f"{ln.value('b', cut.total_b)}, change "
                         f"{ln.value('c', cut.change, signed=True)}"
                         + (f" ({ln.pct('p', cut.change_pct)})" if cut.change_pct is not None
                            else ""))
        inside = cut.within.member if cut.within is not None else None
        lines += [ln.member(f"m{i}", m, cut.change, run.total.change, inside)
                  for i, m in enumerate(cut.members[:SHOWN])]
        rest = cut.members[SHOWN:] + ([cut.others] if cut.others else [])
        if rest and not run.scope.additive:
            # a percent (ratio) is never added across parts: no figure (the note says how many
            # parts the table shows; a line holds only numbers the rows support)
            lines.append("More parts are in the table, not added up: a percent cannot be "
                         "summed across parts.")
        elif rest:
            ch = sum(m.change or 0 for m in rest)
            lines.append(ln.member("o", rest[0], cut.change, inside=inside) if len(rest) == 1 else
                         f"{len(rest)} more parts together: change "
                         f"{ln.value('r', ch, signed=True)}")
    table = None
    if cut.members:
        rows = [[m.label, table_value(m.a), table_value(m.b), table_value(m.change),
                 round(100 * m.share, 1) if m.share is not None else None]
                for m in [*cut.members, *([cut.others] if cut.others else [])]]
        table = WireTable(columns=[cut.dimension_label or "part", nice(run.periods.a),
                                   nice(run.periods.b), "change", "share of change (%)"],
                          rows=rows)
    w = WireFinding(task_id=task.id, agent="sales", title=cut_title(run, cut), status=status,
                    lines=lines, table=table, queries=[q for q in (cut.sql_a, cut.sql_b) if q],
                    note=cut.note)
    return Found(wire=w, cut=cut, retryable=True)
