"""Is there anything new, is the goal reached, and where did the change sit? Code only, no model.

The goal of an investigation is a place: one part of one split that holds most of the change, by
the rule the quick investigation uses (``code_first.stand_out``). It is reached when

* a part of a whole split stands out, and the inside of that part was measured too; or
* a part inside another part holds most of the WHOLE change by the same rule.

"New" is not "another table". A split where no part stands out tells nothing, so a round that
brought only such splits counts as a round with nothing new, and three of them end the job.
"""

from __future__ import annotations

from agentic_reporting.agents.investigation import code_first, planner
from agentic_reporting.agents.investigation.long.cases import Place
from agentic_reporting.agents.investigation.plan import Cut
from agentic_reporting.agents.investigation.run import Run
from agentic_reporting.agents.investigation.tasks import Found

SMALL_SHARE = 0.1                # of the whole change


def _leader(run: Run, cut: Cut | None, whole: float | None) -> str | None:
    """The part of ``cut`` that holds at least ``min_share`` of ``whole`` and leads the next one by
    ``lead``; None when no part does, or when parts cannot be added up."""
    if cut is None or cut.status != "ok" or not whole or not run.scope.additive:
        return None
    parts = [member for member in cut.members if member.a or member.b]
    if len(parts) < 2:
        return None
    shares = sorted(((member.change or 0) / whole, member.label) for member in parts)
    (second, _), (first, label) = shares[-2], shares[-1]
    rule = run.pb.rules.planner
    if label in rule.baseline_parts or first < rule.min_share or first - max(0.0, second) < rule.lead:
        return None
    return label


def _checked(found: list[Found]) -> list[Found]:
    return [f for f in found if f.cut is not None and f.wire.status == "ok" and f.wire.checked]


def place_of(run: Run, found: list[Found]) -> Place | None:
    """Where the change sat: a part of a whole split if one stands out, else a part inside a part."""
    top = code_first.clearest(run, found)
    if top is not None:
        return Place(cut=top.cut, part=top.part)
    for f in _checked(found):
        cut = f.cut
        if cut is None or cut.within is None or cut.dimension is None:
            continue
        part = _leader(run, cut, run.total.change)
        if part is not None:
            return Place(cut=cut.dimension, part=part, within_cut=cut.within.dimension,
                         within_part=cut.within.member)
    return None


def holds(run: Run, found: list[Found], place: Place) -> bool | None:
    """Does ``place`` stand out again in what was found now? None: its split was not measured."""
    for f in _checked(found):
        cut = f.cut
        if cut is None or cut.dimension != place.cut:
            continue
        inside = (cut.within.dimension, cut.within.member) if cut.within else (None, None)
        if inside == (place.within_cut, place.within_part):
            return _leader(run, cut, run.total.change) == place.part
    return None


def a_part_can_lead(run: Run) -> bool:
    """False when no part can ever hold most of the change: a percent has no parts that add up."""
    return run.scope.additive and bool(run.total.change)


def why_no_part_leads(run: Run) -> str:
    """Why more rounds would pay for nothing, or "" when a part can still lead."""
    if a_part_can_lead(run):
        return ""
    return "no_change" if run.scope.additive else "no_parts"


def worth_telling(run: Run, found: list[Found]) -> list[Found]:
    """What the answer's text is written from: without the splits INSIDE a part that holds next to
    nothing of the change, or moves against it. They stay on the page as findings; a sentence about
    them would read like an explanation. A percent has no shares, so nothing inside a part is told."""
    return [f for f in found if f.cut is None or f.cut.within is None or _is_big(run, f.cut)]


def _is_big(run: Run, cut: Cut) -> bool:
    return a_part_can_lead(run) and (cut.change or 0) / (run.total.change or 1) >= SMALL_SHARE


def goal_reached(run: Run, found: list[Found]) -> bool:
    place = place_of(run, found)
    if place is None:
        return False
    if place.within_cut is not None:
        return True
    looked_inside = any(f.cut is not None and f.cut.within is not None
                        and f.cut.within.dimension == place.cut and f.cut.within.member == place.part
                        for f in _checked(found))
    return looked_inside or not planner._drill_cuts(run, place.cut, place.part)


def news_in(run: Run, found: list[Found]) -> set[str]:
    """What these findings say that is worth knowing, as stable keys."""
    out: set[str] = set()
    for f in found:
        wire = f.wire
        if wire.status != "ok" or wire.checked is False:
            continue
        if f.cut is not None:
            part = _leader(run, f.cut, f.cut.change)
            if part is not None:
                inside = f"{f.cut.within.dimension}={f.cut.within.member}" if f.cut.within else ""
                out.add(f"split|{inside}|{f.cut.dimension}|{part}")
        elif wire.agent == "documents":
            out |= {f"document|{source.id}" for source in wire.sources}
        elif wire.agent == "forecast" and f.evidence is not None:
            out.add(f"forecast|{f.evidence.status}")
    return out
