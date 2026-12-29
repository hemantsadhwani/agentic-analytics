"""A percent (ratio) metric and a distinct count, offline: nothing is ever added across parts.

Found by the investigation eval (case i12, "Why did gross margin percent change in Q1 2013?"):
a finding line read "3 more parts together: change -16.2 points". Point changes of a percent
cannot be summed across parts, so no line may carry a sum, a share or "of the whole".
"""

from __future__ import annotations

import re

import pytest
from investigate_helpers import AW, DEC, RoleFake, make_run

from agentic_reporting.agents.investigation import agents, checker, writer
from agentic_reporting.agents.investigation.cuts import CutOptions, run_cut
from agentic_reporting.agents.investigation.plan import Within
from agentic_reporting.agents.investigation.tasks import Task

pytestmark = [pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite"),
              pytest.mark.filterwarnings("ignore::UserWarning")]

I12 = "Why did gross margin percent change in Q1 2013?"
NO_SUM = re.compile(r"(?i)together|of the (?:whole )?(?:rise|fall|change)|accounts? for|share")


def _found(run, *cuts: tuple[str, Within | None]):
    t = Task(id="t1", agent="sales", ask="Which parts?")
    run.board.add([t])
    out = []
    for name, within in cuts:
        f = agents.cut_finding(run, t, run_cut(run.scope, name, run.periods, run.db,
                                               CutOptions(within=within)))
        checker.check_finding(f, run)
        out.append(f)
    return out


def test_a_percent_metric_sums_nothing_in_any_line() -> None:
    run = make_run(I12, RoleFake())
    assert run.scope.metric == "gross_margin_pct" and not run.scope.additive
    found = _found(run, ("product_subcategory", None), ("product_category", None),
                   ("product_subcategory", Within(dimension="product_category", member="Bikes")))
    sub = found[0]
    assert sub.wire.status == "ok" and len(sub.cut.members) > agents.SHOWN
    assert sub.wire.lines[-1] == ("More parts are in the table, not added up: a percent cannot "
                                  "be summed across parts.")
    assert f"Showing {len(sub.cut.members)} of" in sub.wire.note      # how many, in the note
    finding_lines = [x for f in found for x in f.wire.lines]
    ln, _ = writer.build_lines(run, found)
    for line in [*finding_lines, *ln.lines]:
        assert not NO_SUM.search(line), line
    assert all(m.share is None for f in found for m in f.cut.members)
    assert not any(k.endswith((".share", ".whole")) for k in ln.facts)


def test_a_distinct_count_that_does_not_add_up_writes_no_member_line() -> None:
    from agentic_reporting.agents.investigation import dims
    run = make_run(DEC, RoleFake())
    run.scope = dims.scope(AW, "total_orders")          # one order can be in several categories
    found = _found(run, ("product_category", None))
    f = found[0]
    assert f.cut.status == "inconsistent" and f.wire.status == "unchecked"
    assert f.wire.lines == [] and f.cut.members == []
    ln, _ = writer.build_lines(run, found)
    assert not any(x.startswith("By ") for x in ln.lines)


def test_a_percent_summary_may_not_say_a_part_accounts_for_the_change() -> None:
    """The real i12 summary (15 Dec 2026) passed the number check and said "Clothing accounts
    for -5.2 points": a percent's change has no parts that account for it."""
    run = make_run(I12, RoleFake())
    bad = ("Gross margin fell from 8.1% to 4.4%, a change of -3.7 points. Clothing accounts for "
           "-5.2 points and Bikes accounts for -4.7 points.")
    got = checker.ratio_problems(bad)
    assert len(got) == 2 and got[0].startswith("'accounts for': the metric is a percent")
    ok = ("Gross margin fell from 8.1% to 4.4%, a change of -3.7 points. Clothing changed by "
          "-5.2 points and Bikes by -4.7 points, while Accessories rose by 19.5 points.")
    assert checker.ratio_problems(ok) == []
    assert run.scope.additive is False
