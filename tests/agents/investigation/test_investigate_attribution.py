"""The investigation's attribution check (``checker.attribution_problems``), offline.

A summary can use only numbers the lines show (the number check), and since 15 Dec 2026 each
part's figure must stand next to that part's name, and "moved the other way" may be said only
of a part that did. Real output that passed the number check and was wrong: "Reseller accounts
for 102.8% of the fall and moved the other way" (it was Internet that moved the other way).
"""

from __future__ import annotations

import pytest
from investigate_helpers import (
    AW,
    DEC,
    Q1,
    RESELLER_NOTE,
    STANDARD_TASKS,
    RoleFake,
    ask,
    cuts,
    documents,
    drills,
    follow,
    investigator,
    make_run,
    plan,
    rag,
    summary,
)

from agentic_reporting.agents.investigation import checker, writer
from agentic_reporting.agents.investigation.wire import WireInvestigation

pytestmark = [pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite"),
              pytest.mark.filterwarnings("ignore::UserWarning")]

WRONG_WAY = ("Total sales fell by 3,322,795. Reseller accounts for 102.8% of the fall and moved "
             "the other way, while Bikes accounts for 79.0% of the fall.")
WRONG_NAME = "Total sales fell by 3,322,795. Components accounts for 79.0% of the fall."
RIGHT_DEC = ("Total sales fell by 3,322,795. Reseller accounts for 102.8% of the fall, while "
             "Internet moved the other way.")


def dec(*summaries: str) -> RoleFake:
    return RoleFake(Plan=[plan(*STANDARD_TASKS)], CutPicks=[cuts("channel", "product_category")],
                    DrillPicks=[drills()], FollowUp=[follow()],
                    Summary=[summary(s) for s in summaries])


def dec_lines():
    """The December run's writer lines, as the writer builds them, with no model call."""
    from agentic_reporting.agents.investigation import agents
    from agentic_reporting.agents.investigation.cuts import run_cut
    from agentic_reporting.agents.investigation.tasks import Task
    run = make_run(DEC, dec())
    t = Task(id="t1", agent="sales", ask="Which parts?")
    run.board.add([t])
    found = [agents.cut_finding(run, t, run_cut(run.scope, name, run.periods, run.db))
             for name in ("channel", "product_category")]
    for f in found:
        checker.check_finding(f, run)
    ln, _ = writer.build_lines(run, found)
    return run, ln


def problems(text: str) -> list[str]:
    run, ln = dec_lines()
    return checker.attribution_problems(text, ln, writer._years(run, ln), sorted(ln.names))


def test_the_wrong_direction_is_caught() -> None:
    got = problems(WRONG_WAY)
    assert len(got) == 1, got
    assert got[0].startswith("'moved the other way' is said of Reseller, but only Internet moved "
                             "the other way")


def test_a_share_given_to_the_wrong_name_is_caught() -> None:
    got = problems(WRONG_NAME)
    assert got == ["79.0% is the figure of Bikes, not of Components: write it next to Bikes, in "
                   "the same sentence"], got


def test_correct_sentences_pass() -> None:
    for ok in (RIGHT_DEC,
               # the saved real runs (15 Dec 2026), with this run's lines
               "Total sales fell by 3,322,795. Reseller accounts for 102.8% of the fall.",
               "Bikes accounts for 79.0% of the fall, and Components for 17.4%.",
               "Total sales fell from 5,197,155 in November 2013 to 1,874,360 in December 2013: "
               "change -3,322,795 (-63.9%). By channel: Reseller -3,416,235 (102.8% of the "
               "fall); Internet +93,440 (moved the other way).",
               "Reseller fell by 3,416,235, partly offset by Internet.",
               "Internet went against the fall."):
        assert problems(ok) == [], ok


DEC_MOVING = ("Reseller accounts for 102.8% of the fall, moving the other way, while Internet "
              "moved the other way.")


def test_the_real_december_moving_the_other_way_sentence_fails() -> None:
    """Real run, 15 Dec 2026: this passed while only "moved the other way" was listed."""
    got = problems(DEC_MOVING)
    assert got == ["'moving the other way' is said of Reseller, but only Internet moved the other "
                   "way: say it only right after Internet"], got
    assert problems("Reseller accounts for 102.8% of the fall, while Internet moved the other "
                    "way.") == []


@pytest.mark.parametrize("phrase", [
    "moves the other way", "moving the other way", "moved in the other way",
    "went the other way", "going the other way", "ran the other way",
    "moved in the other direction", "went in the opposite direction", "moved the opposite way",
    "moved in the reverse direction", "bucked the fall", "bucking the trend",
    "ran counter to the total", "moved counter to the fall", "moved contrary to the fall",
])
def test_every_wording_of_the_other_way_is_checked(phrase: str) -> None:
    wrong = problems(f"Reseller accounts for 102.8% of the fall and {phrase}.")
    assert len(wrong) == 1, wrong
    assert "' is said of Reseller, but only Internet moved the other way" in wrong[0], wrong
    assert problems(f"Reseller accounts for 102.8% of the fall, while Internet {phrase}.") == []


def test_a_phrase_after_the_right_part_in_another_tense_passes() -> None:
    assert problems("Reseller accounts for 102.8% of the fall, with Internet moving the other "
                    "way.") == []
    assert problems("Internet goes the other way.") == []


def test_the_codes_own_lines_still_pass() -> None:
    from agentic_reporting.agents.investigation import agents
    from agentic_reporting.agents.investigation.cuts import CutOptions, run_cut
    from agentic_reporting.agents.investigation.tasks import Task
    run, ln = dec_lines()
    for line in ln.lines:
        assert checker.attribution_problems(line, ln, writer._years(run, ln),
                                            sorted(ln.names)) == [], line
    # a drill-down's "moved the other way inside X" and the promotion-type line
    t = Task(id="t2", agent="sales", ask="Inside Reseller?")
    run.board.add([t])
    from agentic_reporting.agents.investigation.plan import Within
    found = [agents.cut_finding(run, t, run_cut(run.scope, name, run.periods, run.db,
                                                CutOptions(within=Within(dimension="channel",
                                                                         member="Reseller"))))
             for name in ("product_category", "promotion_type")]
    for f in found:
        checker.check_finding(f, run)
    ln2, _ = writer.build_lines(run, found)
    for line in ln2.lines:
        assert checker.attribution_problems(line, ln2, writer._years(run, ln2),
                                            sorted(ln2.names)) == [], line
    # Q1: Road Bikes moved the other way inside Bikes
    q1 = make_run(Q1, RoleFake())
    t3 = Task(id="t3", agent="sales", ask="Inside Bikes?")
    q1.board.add([t3])
    f = agents.cut_finding(q1, t3, run_cut(q1.scope, "product_subcategory", q1.periods, q1.db,
                                           CutOptions(within=Within(dimension="product_category",
                                                                    member="Bikes"))))
    checker.check_finding(f, q1)
    ln3, _ = writer.build_lines(q1, [f])
    inside = [x for x in ln3.lines if "moved the other way inside Bikes" in x]
    assert inside, ln3.lines
    for line in ln3.lines:
        assert checker.attribution_problems(line, ln3, writer._years(q1, ln3),
                                            sorted(ln3.names)) == [], line


def test_a_figure_that_is_also_a_total_needs_no_name() -> None:
    # +93,440 is Internet's change AND the like-for-like change (Internet is the only source
    # complete in both periods): the like-for-like total needs no name
    assert problems("Like for like, sales rose by 93,440.") == []


def test_direction_words_with_no_part_named_fail() -> None:
    got = problems("Total sales fell by 3,322,795, though one channel moved the other way.")
    assert got and "is said of no named part" in got[0]


def test_end_to_end_one_repair_then_the_right_summary() -> None:
    p = dec(WRONG_WAY, RIGHT_DEC)
    docs_p = RoleFake(RagAnswer=[rag(RESELLER_NOTE), rag(RESELLER_NOTE)])
    a = ask(DEC, investigator(p, docs=documents(docs_p)))
    assert a.answer_mode == "model" and a.text.endswith(RIGHT_DEC.split(". ", 1)[1])
    repair = p.calls("Summary")[1]["messages"][0]["content"]
    assert "REPAIR" in repair and "only Internet moved the other way" in repair


def test_end_to_end_two_wrong_summaries_give_the_code_lines() -> None:
    p = dec(WRONG_NAME, WRONG_NAME)
    docs_p = RoleFake(RagAnswer=[rag(RESELLER_NOTE), rag(RESELLER_NOTE)])
    a = ask(DEC, investigator(p, docs=documents(docs_p)))
    assert a.answer_mode == "code" and "Components accounts" not in a.text
    assert a.check["ok"] is True


def test_the_q1_real_summary_passes(tmp_path) -> None:
    """The saved real Q1 summary (chip 2): a drill-down mover, a part that moved the other way,
    two promotions with their dates."""
    from agentic_reporting.agents.sales_chat.rag import FakeRagProvider
    text = ("Reseller sales rose by 3,008,385, with Touring Bikes accounting for 2,146,858 of the "
            "change while Road Bikes moved the other way. At the same time, the Touring-3000 "
            "Promotion and Touring-1000 Promotion ran from 2012-12-28 to 2013-03-29.")
    p = RoleFake(Plan=[plan(("sales", "Which products account for the rise?"),
                            ("documents", "What promotions ran?"))],
                 CutPicks=[cuts("product_category"), cuts("product_subcategory")],
                 DrillPicks=[drills(("product category: Bikes", "product_subcategory"))],
                 FollowUp=[follow(("documents", "Touring Bikes", "Any Touring promotions?"))],
                 Summary=[summary(text)])
    a = ask(Q1, investigator(p, docs=documents(FakeRagProvider(), indexed=True)))
    assert a.answer_mode == "model", a.check
    assert a.text.endswith(text)
    w = WireInvestigation.model_validate(a.investigation)
    assert w.status == "done"


def _dec_with_drill():
    """December's lines with Reseller split by product category inside it."""
    from agentic_reporting.agents.investigation import agents
    from agentic_reporting.agents.investigation.cuts import CutOptions, run_cut
    from agentic_reporting.agents.investigation.plan import Within
    from agentic_reporting.agents.investigation.tasks import Task
    run = make_run(DEC, dec())
    t = Task(id="t1", agent="sales", ask="Which parts?")
    run.board.add([t])
    found = [agents.cut_finding(run, t, run_cut(run.scope, "channel", run.periods, run.db)),
             agents.cut_finding(run, t, run_cut(run.scope, "product_category", run.periods, run.db)),
             agents.cut_finding(run, t, run_cut(
                 run.scope, "product_category", run.periods, run.db,
                 CutOptions(within=Within(dimension="channel", member="Reseller"))))]
    for f in found:
        checker.check_finding(f, run)
    ln, _ = writer.build_lines(run, found)
    return run, ln, found


def test_a_share_inside_a_mover_is_of_that_movers_change_and_says_so() -> None:
    run, ln, found = _dec_with_drill()
    inside = found[2]
    rows = {r[0]: r for r in inside.wire.table.rows}             # [part, a, b, change, share %]
    reseller = next(r for r in found[0].wire.table.rows if r[0] == "Reseller")
    want = round(100 * rows["Bikes"][3] / reseller[3], 1)    # Bikes' Reseller change / Reseller's
    assert rows["Bikes"][4] == want == 79.5
    bikes = next(x for x in inside.wire.lines if x.startswith("Bikes:"))
    assert bikes.endswith(f"{want}% of Reseller's fall") and "whole" not in bikes
    line = next(x for x in ln.lines if x.startswith("By product category inside Reseller"))
    assert "79.5% of Reseller's fall" in line and "81.7" not in line
    assert not any(k.endswith(".whole") for k in ln.facts)      # the whole share is not offered


def test_a_sentence_that_mixes_the_bases_fails() -> None:
    run, ln, _ = _dec_with_drill()
    years, names = writer._years(run, ln), sorted(ln.names)
    # 79.0% is Bikes' share of the WHOLE fall, said inside Reseller
    bad = "Within Reseller, Bikes accounts for 79.0% of the fall."
    got = checker.attribution_problems(bad, ln, years, names)
    assert got == ["79.0% is a share of the whole change, not of Reseller's change: in a sentence "
                   "about inside Reseller, give the shares of Reseller's own change"], got
    ok = "Within Reseller, Bikes accounts for 79.5% of its fall."
    assert checker.attribution_problems(ok, ln, years, names) == []
    # the mover's own share of the whole, with a part inside it in the same sentence (real
    # Q1 summary, 15 Dec 2026): about Reseller itself, so it passes
    own = ("Reseller accounts for 102.8% of the fall, with Bikes down 2,716,129 inside "
           "Reseller.")
    assert checker.attribution_problems(own, ln, years, names) == []
    assert checker.attribution_problems("Bikes accounts for 79.0% of the fall.", ln, years,
                                        names) == []


def test_inside_a_mover_against_the_total_the_shares_are_of_its_own_change() -> None:
    """Internet rose while the total fell: inside Internet the shares are of Internet's rise."""
    from agentic_reporting.agents.investigation import agents
    from agentic_reporting.agents.investigation.cuts import CutOptions, run_cut
    from agentic_reporting.agents.investigation.plan import Within
    from agentic_reporting.agents.investigation.tasks import Task
    run = make_run(DEC, dec())
    t = Task(id="t1", agent="sales", ask="Which parts?")
    cut = run_cut(run.scope, "product_category", run.periods, run.db,
                  CutOptions(within=Within(dimension="channel", member="Internet")))
    f = agents.cut_finding(run, t, cut)
    assert cut.change > 0 > run.total.change
    ups = [x for x in f.wire.lines[1:] if "% of Internet's rise" in x]
    assert ups and all("fall" not in x for x in ups)
    for m in cut.members:
        if m.share and m.share > 0:
            assert abs(100 * m.change / cut.change - 100 * m.share) < 1e-6


def test_a_sentence_that_only_repeats_the_headline_is_dropped() -> None:
    run, ln = dec_lines()
    years, names = writer._years(run, ln), sorted(ln.names)
    kept, dropped = checker.drop_headline_repeats(
        "Total sales fell by 3,322,795. Reseller accounts for 102.8% of the fall, while Internet "
        "moved the other way.", ln, years, names, set())
    assert dropped == ["Total sales fell by 3,322,795."]
    assert kept == "Reseller accounts for 102.8% of the fall, while Internet moved the other way."
    # a sentence that adds a part stays whole, even with the headline's number in it
    kept, dropped = checker.drop_headline_repeats(
        "Total sales fell by 3,322,795, with Reseller accounting for 102.8% of the fall.", ln,
        years, names, set())
    assert dropped == [] and kept.startswith("Total sales fell by 3,322,795, with Reseller")


def test_a_percent_headline_repeat_is_dropped_and_all_dropped_means_code_lines() -> None:
    from agentic_reporting.agents.investigation.lines import Lines
    run = make_run("Why did gross margin percent change in Q1 2013?", dec())
    ln = Lines(run.scope)
    writer.headline(run, ln)
    years = writer._years(run, ln)
    kept, dropped = checker.drop_headline_repeats("Gross margin fell 3.7 points.", ln, years, [],
                                                  set())
    assert (kept, dropped) == ("", ["Gross margin fell 3.7 points."])


def test_end_to_end_a_summary_that_only_repeats_the_headline_gives_the_code_lines() -> None:
    p = dec("Total sales fell by 3,322,795.")
    docs_p = RoleFake(RagAnswer=[rag(RESELLER_NOTE), rag(RESELLER_NOTE)])
    a = ask(DEC, investigator(p, docs=documents(docs_p)))
    assert a.answer_mode == "code" and "Total sales fell by 3,322,795." not in a.text
    # the code-written answer: lead, headline, then one line per kind of evidence
    assert a.text.startswith("Data gap: December 2013 has no reseller data")
    assert ("Internet +93,440 (moved the other way). At the same time, the data note "
            "\"Reseller data ends on 29 November 2013\" was recorded.") in a.text
    assert a.text.endswith("was recorded.")
