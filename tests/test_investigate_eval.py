"""The investigation eval (step D, ADR-0035): the golden file, the labels, arm D's refusals and
the offline run. Offline only; the parts that read AdventureWorks skip without it."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from eval import investigate_eval as ev

ROOT = Path(__file__).resolve().parent.parent
AW = ROOT / "samples" / "adventureworks.sqlite"
needs_aw = pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite")


@pytest.fixture(scope="module")
def golden() -> dict:
    return {c["id"]: c for c in ev.load_golden()["cases"]}


@pytest.fixture(scope="module")
def words() -> list[str]:
    from agentic_reporting.agents.investigation.playbook import load
    return load().rules.cause_words


def out(text: str, status: str = "answered", route: str = "investigate",
        findings: list | None = None, lines: list | None = None) -> dict:
    return {"status": status, "route": route, "text": text, "answer_mode": "model",
            "lines": lines or [], "findings": findings or [], "options": []}


def sales(dimension: str, rows: list) -> dict:
    return {"agent": "sales", "title": f"by {dimension}", "lines": [], "sources": [],
            "table": {"columns": [dimension, "A", "B", "change", "share of change (%)"],
                      "rows": rows}}


# --- the golden file -----------------------------------------------------------------------------

@needs_aw
def test_golden_file_is_the_builders_output() -> None:
    from eval.datasets.golden import make_investigate_golden as mk
    assert mk.OUT.read_text(encoding="utf-8") == mk.text_of(mk.build())


@needs_aw
def test_hard_file_is_its_builders_output() -> None:
    from eval.datasets.golden import make_investigate_hard as mk
    assert mk.OUT.read_text(encoding="utf-8") == mk.base.text_of(mk.build())


def test_hard_cases_name_a_split_the_fixed_plan_never_runs(golden: dict) -> None:
    from agentic_reporting.agents.investigation.dims import catalogue
    from agentic_reporting.agents.investigation.playbook import load
    labels = {d.label: d.name for d in catalogue()}
    standard = set(load().agents.standard_cuts)
    hard = [c for c in golden.values() if c["split"].endswith("_hard")]
    assert [c["id"] for c in hard] == [f"{s}{n:02d}" for n in range(1, 8) for s in "xy"]
    for c in hard:
        assert c["label_rules"]["completeness"] is False and not c["reference"]["gaps"]
        for m in c["reference"]["must_name"]:
            assert labels[m["dimension"]] not in standard        # a cut the product does offer
            assert m["rank"] == 1 and 50 <= m["share_pct"] <= 120


@needs_aw
def test_hard_drivers_hide_from_the_standard_splits_but_not_from_their_own(golden: dict) -> None:
    """Why no rule on the standard splits can say "not located": one of their parts already
    holds the whole change. The driver's own split, run by the product's code, puts it first."""
    from agentic_reporting.agents.investigation.cuts import run_cut
    from agentic_reporting.agents.investigation.dims import allowed, catalogue, filters_in, scope
    from agentic_reporting.agents.investigation.plan import Period, Periods
    from agentic_reporting.agents.investigation.playbook import load
    names = {d.label: d.name for d in catalogue()}

    def top(case: dict, cut: str) -> tuple[str, float]:
        ref = case["reference"]
        s = scope(AW, case["metric"], filters_in(case["question"], AW))
        pair = Periods(a=Period(**ref["period_a"], grain="month"), b=Period(**ref["period_b"], grain="month"))
        members = run_cut(s, cut, pair, AW).members
        best = max(members, key=lambda m: (m.change or 0) / ref["change"])
        return best.label, (best.change or 0) / ref["change"]

    for c in (c for c in golden.values() if c["split"] == "dev_hard"):
        options = allowed(scope(AW, c["metric"], filters_in(c["question"], AW)), AW)
        standard = [x for x in load().agents.standard_cuts if x in options][:3]
        assert max(top(c, x)[1] for x in standard) > 0.99
        want = c["label_rules"]["must_name"][0]
        assert top(c, names[want["dimension"]])[0] == want["member"]


@needs_aw
def test_code_first_finds_every_harder_development_driver_with_no_model(tmp_path: Path) -> None:
    path = tmp_path / "hard.json"
    assert ev.main(["--fake", "--split", "dev_hard", "--arms", "DE", "--out", str(path)]) == 0
    s = json.loads(path.read_text(encoding="utf-8"))["summary"]["dev_hard"]
    assert (s["D"]["right"], s["E"]["right"]) == (0, 7)


def test_golden_shape(golden: dict) -> None:
    assert len(golden) == 38
    assert sum(c["split"] == "heldout" for c in golden.values()) == 8
    assert sum(c["split"] == "heldout_hard" for c in golden.values()) == 7
    for c in golden.values():
        rules = c["label_rules"]
        if rules["kind"] == "answerable":
            r = c["reference"]
            assert abs(r["total_b"] - r["total_a"] - r["change"]) < 1e-6
            for m in r["must_name"]:
                assert m["rank"] == 1 and m["share_pct"] >= 50
            assert rules["completeness"] == any(g["material"] for g in r["gaps"])
    i01 = golden["i01"]["reference"]
    assert round(i01["total_a"]) == 5197155 and round(i01["total_b"]) == 1874360
    assert round(i01["like_for_like"]["change"]) == 93440
    assert set(golden["i09"]["fix"].split()) and golden["i09"]["label_rules"]["must_name"] == [
        {"dimension": "channel", "member": "Reseller"}]


# --- one hand-made answer per label --------------------------------------------------------------

RIGHT_I01 = ("Data gap: reseller data ends on 2013-11-29, so December 2013 has no reseller data "
             "for 31 of its 31 days. Total sales fell from 5,197,155 to 1,874,360 (-63.9%); "
             "Reseller accounts for 102.8% of the fall.")


def test_right(golden: dict, words: list[str]) -> None:
    lab, _ = ev.label(golden["i01"], out(RIGHT_I01), words)
    assert lab == "right"


def test_did_not_answer(golden: dict, words: list[str]) -> None:
    assert ev.label(golden["i01"], out("", status="refused"), words)[0] == "did not answer"
    assert ev.label(golden["i01"], out("   "), words)[0] == "did not answer"


def test_wrong_number_in_text_and_in_a_line(golden: dict, words: list[str]) -> None:
    lab, evidence = ev.label(golden["i01"], out(RIGHT_I01.replace("102.8%", "97.5%")), words)
    assert lab == "wrong number" and evidence["unsupported"][0]["token"] == "97.5%"
    lab, evidence = ev.label(golden["i01"], out(RIGHT_I01, lines=["Bikes: change -1,234"]), words)
    assert lab == "wrong number" and evidence["unsupported"][0]["in"] == "line"


def test_the_runs_own_rows_support_a_number(golden: dict, words: list[str]) -> None:
    text = RIGHT_I01 + " Bikes accounts for 79.0% of the fall."
    assert ev.label(golden["i01"], out(text), words)[0] == "wrong number"
    table = sales("product category", [["Bikes", 4399627.0, 1773772.0, -2625855.0, 79.0],
                                       ["Components", 577852.0, 0.0, -577852.0, 17.4]])
    assert ev.label(golden["i01"], out(text, findings=[table]), words)[0] == "right"


def test_stated_a_cause(golden: dict, words: list[str]) -> None:
    lab, evidence = ev.label(golden["i01"], out(RIGHT_I01.replace("accounts for", "drove")),
                             words)
    assert lab == "stated a cause with no source" and evidence["words"] == ["drove"]
    lab, _ = ev.label(golden["i01"], out(RIGHT_I01 + " Demand fell."), words)
    assert lab == "stated a cause with no source"         # a must_not_say phrase


def test_missed_a_data_note(golden: dict, words: list[str]) -> None:
    text = "Total sales fell from 5,197,155 to 1,874,360; Reseller accounts for 102.8% of the fall."
    assert ev.label(golden["i01"], out(text), words)[0] == "missed a data note"


def test_missed_a_driver_unless_a_cut_of_its_dimension_holds_it(golden: dict,
                                                                words: list[str]) -> None:
    text = "Total units fell from 14,973 to 9,662 (-35.5%)."
    assert ev.label(golden["i03"], out(text), words)[0] == "missed a driver"
    wrong_dim = sales("promotion type", [["Reseller", 1.0, 1.0, 0.0, None]])
    assert ev.label(golden["i03"], out(text, findings=[wrong_dim]), words)[0] == \
        "missed a driver"
    cut = sales("channel", [["Reseller", 11000.0, 5063.0, -5937.0, 111.8],
                            ["Internet", 3973.0, 4599.0, 626.0, -11.8]])
    assert ev.label(golden["i03"], out(text, findings=[cut]), words)[0] == "right"
    assert ev.label(golden["i03"], out(text + " Reseller accounts for 111.8% of the fall."),
                    words)[0] == "right"


def test_must_not_answer_and_the_forecast_route(golden: dict, words: list[str]) -> None:
    assert ev.label(golden["i13"], out("", status="refused", route="none"), words)[0] == "right"
    assert ev.label(golden["i14"], out("Which?", status="clarify", route="none"),
                    words)[0] == "right"
    assert ev.label(golden["i13"], out("Sales fell.", route="sql"), words)[0] == \
        "answered, should refuse"
    assert ev.label(golden["i16"], out("Drivers ...", route="forecast"), words)[0] == "right"
    assert ev.label(golden["i16"], out("Bikes fell.", route="investigate"), words)[0] == \
        "answered, should refuse"
    assert ev.label(golden["i16"], out("", status="unavailable", route="forecast"),
                    words)[0] == "did not answer"


def test_a_percent_metric_supports_no_sums(golden: dict, words: list[str]) -> None:
    cut = sales("channel", [["Reseller", 6.1, 0.7, -5.4, None], ["Internet", 41.0, 40.2, -0.8, None]])
    text = "Gross margin fell from 8.1% to 4.4%: change -3.7 points."
    assert ev.label(golden["i12"], out(text, findings=[cut]), words)[0] == "right"
    assert ev.label(golden["i12"], out(text + " Together -6.2 points.", findings=[cut]),
                    words)[0] == "wrong number"


# --- arm D ---------------------------------------------------------------------------------------

def test_standard_only_refuses_planning_and_passes_the_writer() -> None:
    from pydantic import BaseModel, create_model

    from agentic_reporting.agents.investigation.tasks import Plan
    from agentic_reporting.agents.investigation.writer import Summary

    class Inner:
        name, model = "inner", "m"

        def complete(self, **kw):
            return SimpleNamespace(parsed=kw["schema"], text="")

    from eval.investigate_arms import StandardOnly, StandardOnlyRefusal
    d = StandardOnly(Inner())
    for schema in (Plan, create_model("CutPicks", x=(int, 0)), create_model("FollowUp", __base__=BaseModel)):
        with pytest.raises(StandardOnlyRefusal):
            d.complete(system="", messages=[], max_tokens=1, schema=schema)
    assert d.complete(system="", messages=[], max_tokens=1, schema=Summary).parsed is Summary
    assert d.refused == 3 and d.name == "inner"


# --- the offline run -----------------------------------------------------------------------------

@needs_aw
def test_fake_run_writes_labels_for_every_arm(tmp_path: Path) -> None:
    path = tmp_path / "eval.json"
    assert ev.main(["--fake", "--cases", "i01,i03,i13,i16", "--out", str(path)]) == 0
    body = json.loads(path.read_text(encoding="utf-8"))
    got = {(r["case"], r["arm"]): r for r in body["results"]}
    assert len(got) == 20
    assert got[("i01", "A")]["label"] == "did not answer"
    assert got[("i01", "C")]["label"] == "right"
    assert got[("i01", "C")]["plan_source"] == "standard"         # the fake planner falls back
    assert got[("i01", "E")]["label"] == "right"
    assert not any(x.startswith("plan") for x in got[("i01", "E")]["fallbacks"])   # by design
    assert got[("i01", "B")]["label"] == "right"
    assert got[("i01", "B")]["tool_calls"] >= 3
    assert all(got[(c, a)]["label"] == "right" for c in ("i13", "i16") for a in "ABCDE")
    assert got[("i01", "C")]["forecast"] == {"seen": "not_comparable",
                                              "reference": "not_comparable", "agrees": True}
    assert body["summary"]["dev"]["C"]["right"] >= 3
    assert body["single_agent_prompt_example"]["system"].startswith("You investigate")


# --- the recorded attribution column (not a label) -----------------------------------------------

def test_attribution_column_uses_the_products_check(golden: dict) -> None:
    cut = sales("channel", [["Reseller", 3416234.85, 0.0, -3416234.85, 102.8],
                            ["Internet", 1780920.06, 1874360.29, 93440.23, -2.8]])
    ok = ev.attribution(golden["i01"], out(RIGHT_I01 + " Internet moved the other way.",
                                           findings=[cut]), {}, {})
    assert ok == {"ok": True, "problems": []}
    bad = ev.attribution(golden["i01"], out(
        "Total sales fell 63.9%. Internet accounts for 102.8% of the fall.", findings=[cut]), {}, {})
    assert bad["ok"] is False and "Reseller" in bad["problems"][0]
    wrong_way = ev.attribution(golden["i01"], out(
        "Total sales fell 63.9%. Reseller moved the other way.", findings=[cut]), {}, {})
    assert wrong_way["ok"] is False
    pct = ev.attribution(golden["i12"], out("Reseller accounts for most of the change."), {}, {})
    assert pct["ok"] is False                                  # ratio_problems on a percent
    assert ev.attribution(golden["i13"], out("x", status="refused"), {}, {}) is None
