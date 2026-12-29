"""The four specialists (agents/investigation/agents/), one at a time, offline."""

from __future__ import annotations

from typing import Any

import pytest
from investigate_helpers import (
    AW,
    DEC,
    JUNE,
    Q1,
    RESELLER_NOTE,
    RoleFake,
    cuts,
    documents,
    drills,
    make_run,
    rag,
)

from agentic_reporting.agents.investigation import agents
from agentic_reporting.agents.investigation.plan import Within
from agentic_reporting.agents.investigation.tasks import Task

pytestmark = pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite")


def task(agent: str, **kw: Any) -> Task:
    return Task(id="t1", agent=agent, ask="What happened?", **kw)


def lines(res) -> list[str]:
    return [x for f in res.found for x in f.wire.lines]


# --- sales analyst ---------------------------------------------------------------------------

def test_the_analyst_runs_the_picked_cuts_with_code_lines() -> None:
    p = RoleFake(CutPicks=[cuts("channel", "product_category")], DrillPicks=[drills()])
    run = make_run(DEC, p)
    t = task("sales")
    res = agents.execute(run, t)
    assert res.status == "done"
    assert [f.wire.title for f in res.found] == ["Total sales by channel",
                                                 "Total sales by product category"]
    assert lines(res)[:2] == ["Reseller: 3,416,235 to 0, change -3,416,235, 102.8% of the fall",
                              "Internet: 1,780,920 to 1,874,360, change +93,440, moved the "
                              "other way"]
    assert t.steps == ["by channel", "by product category"]
    assert all(f.wire.queries and "SELECT" in f.wire.queries[0] for f in res.found)
    schema = p.calls("CutPicks")[0]["schema"].model_json_schema()
    assert "enum" in str(schema) and "colour" in str(schema)       # picks are a typed list


def test_a_pick_outside_the_list_is_repaired_then_the_standard_cuts_run() -> None:
    p = RoleFake(CutPicks=[cuts("weather"), cuts("weather"), cuts("still weather"),
                           cuts("nope")], DrillPicks=[drills()])
    run = make_run(Q1, p)
    t = task("sales")
    res = agents.execute(run, t)
    assert t.steps[0] == "standard cuts (the model's picks failed)"
    # reseller sales: channel is not offered, so the standard cuts start at product category
    assert [f.cut.dimension for f in res.found] == ["product_category", "sales_territory_group",
                                                    "product_subcategory"]


def test_a_drill_down_runs_inside_the_picked_member() -> None:
    p = RoleFake(CutPicks=[cuts("product_category")],
                 DrillPicks=[drills(("product category: Bikes", "product_subcategory"))])
    run = make_run(Q1, p)
    res = agents.execute(run, task("sales"))
    drill = res.found[-1]
    assert drill.cut.within == Within(dimension="product_category", member="Bikes")
    assert drill.wire.title == "Reseller sales by product subcategory, inside Bikes"
    touring = next(x for x in drill.wire.lines if x.startswith("Touring Bikes"))
    assert touring.endswith("103.7% of Bikes' rise")          # one basis, named (Fix 14)
    inside = p.calls("DrillPicks")[0]["schema"].model_json_schema()
    assert "product category: Bikes" in str(inside)


def test_a_drill_task_from_round_two_splits_inside_its_member() -> None:
    p = RoleFake(CutPicks=[cuts("product_category")])
    run = make_run(JUNE, p)
    t = task("sales", round=2, within=Within(dimension="channel", member="Reseller"))
    res = agents.execute(run, t)
    assert t.steps == ["by product category, inside Reseller"]
    assert res.found[0].cut.total_b == 4637
    assert "DrillPicks" not in p.asked              # one level of drill-down only


# --- forecast check (tool only) --------------------------------------------------------------

@pytest.fixture(scope="module")
def store(tmp_path_factory) -> str:
    pytest.importorskip("mcp")
    from eval.fixture_store import build_store
    return str(build_store(tmp_path_factory.mktemp("fc") / "forecast_store.sqlite"))


def test_the_forecast_check_calls_the_tool_and_says_inside(store: str) -> None:
    run = make_run("Why did total units change in November 2013?", RoleFake(), forecasts=store)
    res = agents.execute(run, task("forecast"))
    f = res.found[0]
    assert f.evidence.status == "inside" and f.wire.status == "ok"
    assert f.wire.lines == ["Forecast for total units in 2013-11 (p50): 1,540; actual 1,547: "
                            "inside the 80% band."]
    assert f.wire.queries[0].startswith("forecast_vs_actual ")


def test_the_forecast_check_says_not_comparable_with_the_reason(store: str) -> None:
    run = make_run(DEC, RoleFake(), forecasts=store)
    f = agents.execute(run, task("forecast")).found[0]
    assert f.evidence.status == "not_comparable"
    assert f.wire.lines[0] == ("The forecast for total units cannot be compared with the actual: "
                               "reseller data stops inside November 2013.")


# --- documents -------------------------------------------------------------------------------

def test_promotions_count_only_when_they_began_or_ended_within_the_two_periods() -> None:
    run = make_run(Q1, RoleFake())
    rows = agents.promotion_rows(AW, ["Touring-1000 Promotion", "Volume Discount 11 to 14",
                                      "No Discount", "Half-Price Pedal Sale",
                                      "Road-650 Overstock"])
    got = {n: agents.promotion_counts(r, run, "Reseller") for n, r in rows.items()}
    assert got["Touring-1000 Promotion"] == (True, "")
    assert got["Volume Discount 11 to 14"] == (False, "ran through both periods unchanged")
    assert got["No Discount"][0] is False
    assert got["Half-Price Pedal Sale"] == (False, "for Customer customers, not Reseller")
    assert got["Road-650 Overstock"] == (False, "ran outside both periods")


def test_documents_cite_what_the_model_cites_among_the_eligible() -> None:
    docs_p = RoleFake(RagAnswer=[rag(RESELLER_NOTE)])
    run = make_run(DEC, RoleFake(), docs=documents(docs_p))
    t = task("documents")
    res = agents.execute(run, t)
    f = res.found[0]
    assert f.wire.status == "ok" and [s.id for s in f.wire.sources] == [RESELLER_NOTE]
    assert f.wire.lines == [f"Data note: Reseller data ends on 29 November 2013 [{RESELLER_NOTE}]."]
    assert f.wire.note == "8 more promotions or data notes in these periods were not cited."
    assert res.record["not_cited"] == 8 == len(res.record["eligible"]) - 1    # counted by code
    given = docs_p.calls("RagAnswer")[0]["messages"][0]["content"]
    assert "Mountain-500 Silver Clearance Sale" in given            # ended inside December
    assert "No Discount" not in given and "Touring" not in given   # never / outside the periods
    assert given.index("data_note:") < given.index("promotion:")   # notes first


def test_documents_with_an_index_search_only_the_eligible(tmp_path) -> None:
    from agentic_reporting.agents.sales_chat.rag import FakeRagProvider
    run = make_run(Q1, RoleFake(), docs=documents(FakeRagProvider(), indexed=True))
    res = agents.execute(run, task("documents", round=2, mover="Touring Bikes",
                                   terms=["Touring Bikes"]))
    f = res.found[0]
    ids = sorted(s.id for s in f.wire.sources)
    assert ids == ["promotion:touring-1000-promotion", "promotion:touring-3000-promotion"]
    assert any("New Product, for Reseller" in x and "ran 2012-12-28 to 2013-03-29" in x
               for x in f.wire.lines)


def test_documents_found_nothing_is_a_finding_not_a_failure() -> None:
    run = make_run(JUNE, RoleFake(), docs=documents(RoleFake()))
    res = agents.execute(run, task("documents"))
    assert res.status == "done" and res.found[0].wire.status == "nothing"


def test_a_documents_model_failure_lists_the_eligible_by_code() -> None:
    docs_p = RoleFake(RagAnswer=[RuntimeError("model down")])
    run = make_run(DEC, RoleFake(), docs=documents(docs_p))
    f = agents.execute(run, task("documents")).found[0]
    assert f.wire.status == "ok" and "listed by code" in f.wire.note
    assert RESELLER_NOTE in [s.id for s in f.wire.sources]


# --- relationships ---------------------------------------------------------------------------

def test_relationships_ask_the_graph_route_a_code_built_question(monkeypatch) -> None:
    from agentic_reporting.agents.sales_chat import graph_chat
    from agentic_reporting.agents.sales_chat.chat import ChatAnswer
    asked = []

    def fake_graph_answer(q: str, idx: Any, graph: Any, db: Any) -> ChatAnswer:
        asked.append(q)
        return ChatAnswer("answered", q, "3 found", route="graph", cypher="MATCH (m) RETURN m",
                          columns=["Product subcategory", "Product model"],
                          rows=[["Touring Bikes", "Touring-1000"], ["Touring Bikes", "Touring-2000"],
                                ["Touring Bikes", "Touring-3000"]])
    monkeypatch.setattr(graph_chat, "graph_answer", fake_graph_answer)
    run = make_run(Q1, RoleFake())
    run.graph = object()
    res = agents.execute(run, task("relationships", round=2, mover="Touring Bikes",
                                   mover_cut="product_subcategory"))
    assert asked == ["Which product models are in the Touring Bikes subcategory?"]
    assert res.found[0].wire.lines == [
        "Touring Bikes holds these product models: Touring-1000, Touring-2000, Touring-3000."]


def test_relationships_that_list_no_name_say_nothing(monkeypatch) -> None:
    from agentic_reporting.agents.sales_chat import graph_chat
    from agentic_reporting.agents.sales_chat.chat import ChatAnswer
    empty = ChatAnswer("answered", "", "", route="graph")
    monkeypatch.setattr(graph_chat, "graph_answer", lambda *_: empty)
    run = make_run(Q1, RoleFake())
    run.graph = object()
    res = agents.execute(run, task("relationships", round=2, mover="Touring Bikes",
                                   mover_cut="product_subcategory"))
    assert (res.status, res.found[0].wire.status, res.found[0].wire.lines) == ("done", "nothing", [])


def test_relationships_without_a_graph_fail_with_a_note() -> None:
    res = agents.execute(make_run(Q1, RoleFake()), task("relationships"))
    assert res.status == "failed" and "no knowledge graph" in res.note
