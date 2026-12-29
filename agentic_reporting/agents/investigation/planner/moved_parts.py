"""The parts that moved with the total, and how each can be split again."""

from __future__ import annotations

from dataclasses import dataclass

from agentic_reporting.agents.investigation.plan import Within
from agentic_reporting.agents.investigation.run import Run
from agentic_reporting.agents.investigation.tasks import Found
from agentic_reporting.data.schema_graph import DEFAULT_METRICS


@dataclass(frozen=True)
class Mover:
    """A part that moved with the total: its name, the cut it is a member of, its share of the
    WHOLE change (code: its change over the scope's total change), and whether it came from a
    drill-down (then it cannot be drilled into again: one level of ``Within`` only)."""
    label: str
    cut: str
    share: float
    nested: bool = False


def movers(run: Run, found: list[Found]) -> list[Mover]:
    """The top two members of each checked sales cut that moved with the total (drill-downs
    included), biggest share of the whole change first, one entry per name."""
    from agentic_reporting.agents.investigation.cuts import NO_LABEL
    whole = run.total.change
    out: dict[str, Mover] = {}
    for f in found:
        c = f.cut
        if f.wire.agent != "sales" or c is None or f.wire.status != "ok" or not f.wire.checked:
            continue
        if c.dimension is None or not whole:
            continue
        ranked = sorted((m for m in c.members if m.change and m.label != NO_LABEL
                         and m.change / whole > 0), key=lambda m: -(m.change or 0) / whole)[:2]
        for m in ranked:
            mv = Mover(m.label, c.dimension, (m.change or 0) / whole, c.within is not None)
            if m.label not in out or (out[m.label].nested and not mv.nested) or (
                    out[m.label].nested == mv.nested and out[m.label].share < mv.share):
                out[m.label] = mv
    return sorted(out.values(), key=lambda x: -x.share)


def drill_cuts(run: Run, cut: str, member: str) -> list[str]:
    """The cuts that can split one part again, such as "by country" inside Bikes."""
    from agentic_reporting.agents.investigation.cuts import _within_filter
    from agentic_reporting.agents.investigation.dims import allowed
    try:
        f = _within_filter(Within(dimension=cut, member=member), run.scope, run.db,
                           DEFAULT_METRICS)
    except Exception:  # noqa: BLE001  a cut that cannot be used here offers no drill
        return []
    return allowed(run.scope.model_copy(update={"filters": [*run.scope.filters, f]}), run.db)
