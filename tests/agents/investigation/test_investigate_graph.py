"""The investigation graph end to end, offline: the fan-out runs tasks at the same time and
keeps going when one fails or is slow; the progress updates follow the contract; the caps
give a partial answer; the writer's checks and fallback; the cause-word rule; the record."""

from __future__ import annotations

import threading
import time
from typing import Any

import pytest
from investigate_helpers import (
    AW,
    DEC,
    JUNE,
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
    plan,
    rag,
    summary,
)

from agentic_reporting.agents.investigation import agents, checker, graph, writer
from agentic_reporting.agents.investigation.agents import run_task
from agentic_reporting.agents.investigation.tasks import Result
from agentic_reporting.agents.investigation.wire import WireInvestigation
from agentic_reporting.core import progress
from agentic_reporting.core.store.memory import MemoryStore

pytestmark = [pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite"),
              pytest.mark.filterwarnings("ignore::UserWarning")]

GOOD_DEC = ("Total sales fell by 3,322,795. Reseller accounts for 102.8% of the fall, while "
            "Internet moved the other way.")


def dec_planner(**over: Any) -> RoleFake:
    scripts = dict(Plan=[plan(*STANDARD_TASKS)], CutPicks=[cuts("channel", "product_category")],
                   DrillPicks=[drills()], FollowUp=[follow()], Summary=[summary(GOOD_DEC)])
    scripts.update(over)
    return RoleFake(**scripts)


def test_december_end_to_end_leads_with_the_data_gap() -> None:
    docs_p = RoleFake(RagAnswer=[rag(RESELLER_NOTE), rag(RESELLER_NOTE)])
    store = MemoryStore()
    inv = investigator(dec_planner(), docs=documents(docs_p), store=store)
    a = ask(DEC, inv)
    assert (a.status, a.route, a.answer_mode) == ("answered", "investigate", "model")
    assert a.text.startswith("Data gap: December 2013 has no reseller data: reseller data ends "
                             "on 29 November 2013 (31 of 31 days missing). The periods are not "
                             "like for like. Like for like (Internet only")
    assert "2013-11-29" not in a.text and a.check["ok"] is True       # plain dates, checked
    assert "Like for like (Internet only" in a.text and "+93,440 (+5.2%)" in a.text
    kept = GOOD_DEC.split(". ", 1)[1]                 # its first sentence repeated the headline
    assert a.text.endswith(kept) and "Total sales fell by 3,322,795." not in a.text
    assert a.check["ok"] is True
    # the order: the data gap, the like-for-like, code's headline, then the model's sentences
    head = ("Total sales fell from 5,197,155 in November 2013 to 1,874,360 in December 2013 "
            "(-3,322,795, -63.9%).")
    assert a.text.index("Like for like") < a.text.index(head) < a.text.index(kept)
    w = WireInvestigation.model_validate(a.investigation)
    assert w.status == "done" and w.plan_source == "planner"
    # round 1's minimum (the standard splits, code), then the planner's tasks; the scripted
    # analyst picked channel and product category, both measured already: skipped as repeats
    assert [(t.agent, t.round, t.status) for t in w.tasks] == [
        ("sales", 1, "done"), ("sales", 1, "skipped"), ("forecast", 1, "skipped"),
        ("documents", 1, "done"), ("documents", 2, "done"),
        ("sales", 2, "done")]                                   # + the promotion-type split
    assert w.tasks[0].steps == ["by channel", "by product category", "by sales territory group"]
    assert w.tasks[0].note.startswith("added by the playbook rule (the standard splits")
    assert w.tasks[1].note == "Already measured by another task."
    sales = [f for f in w.findings if f.agent == "sales"]
    # channel, category, territory group (the minimum), by promotion type inside Reseller
    assert [f.checked for f in sales] == [True, True, True, True]
    assert w.data_notes == [
        "December 2013 has no reseller data: reseller data ends on 29 November 2013 (31 of 31 days missing).",
        "November 2013 is missing its last day of reseller data (1 of 30 days); the comparison "
        "keeps the full month."]
    forecast = next((f for f in w.findings if f.agent == "forecast"), None)
    assert forecast is None or "runs past" not in forecast.note
    body = a.to_dict()
    assert body["route"] == "investigate" and body["investigation"]["id"] == w.id
    rec = store.get("org", "investigation", w.id)
    assert rec["status"] == "done" and rec["plan_source"] == "planner"
    assert rec["tasks"][0]["used"]["cuts"][0]["sql"][0].startswith("SELECT")
    assert rec["model_calls"] == w.model_calls


def test_q1_story_touring_bikes_and_the_touring_promotions(tmp_path) -> None:
    from agentic_reporting.agents.sales_chat.rag import FakeRagProvider
    p = RoleFake(Plan=[plan(("sales", "Which products account for the rise?"),
                            ("documents", "What promotions ran?"))],
                 CutPicks=[cuts("product_category"), cuts("product_subcategory")],
                 DrillPicks=[drills(("product category: Bikes", "product_subcategory"))],
                 FollowUp=[follow(("documents", "Touring Bikes", "Any Touring promotions?"))],
                 Summary=[summary("Reseller sales rose by 3,008,385; Touring Bikes accounts for "
                                  "103.7% of Bikes' rise. At the same time two New Product "
                                  "promotions ran: Touring-1000 Promotion and Touring-3000 "
                                  "Promotion.")])
    docs = documents(FakeRagProvider(), indexed=True)
    a = ask(Q1, investigator(p, docs=docs))
    assert a.answer_mode == "model", a.investigation and a.check
    w = WireInvestigation.model_validate(a.investigation)
    round2 = [f for f in w.findings if f.title.startswith("Promotions and data notes for")]
    assert sorted(s.id for s in round2[0].sources) == ["promotion:touring-1000-promotion",
                                                       "promotion:touring-3000-promotion"]


def test_the_fan_out_runs_tasks_at_the_same_time(monkeypatch) -> None:
    """Four tasks (round 1's minimum and the plan's three) wait for each other at a barrier:
    they pass only if all run at once."""
    gate = threading.Barrier(4, timeout=10)
    seen: dict[str, str] = {}

    def meet(run: Any, task: Any) -> Result:
        gate.wait()
        seen[task.id] = threading.current_thread().name
        return Result(task.id, "done")
    for name in ("sales", "forecast", "documents"):
        monkeypatch.setattr(run_task, name, meet)
    p = dec_planner(Summary=[summary(GOOD_DEC)])
    a = ask(JUNE, investigator(p, docs=documents(None), forecasts="store.sqlite"))
    w = WireInvestigation.model_validate(a.investigation)
    assert [t.status for t in w.tasks] == ["done", "done", "done", "done"]
    assert len(set(seen.values())) == 4


def test_one_failed_task_never_blocks_the_others(monkeypatch) -> None:
    def broken(run: Any, task: Any) -> Result:
        raise RuntimeError("the store is gone")
    monkeypatch.setattr(run_task, "forecast", broken)
    docs_p = RoleFake(RagAnswer=[rag(), rag()])
    a = ask(JUNE, investigator(dec_planner(), docs=documents(docs_p),
                               forecasts="store.sqlite"))
    w = WireInvestigation.model_validate(a.investigation)
    by = {t.agent: t for t in w.tasks if t.round == 1}
    assert by["forecast"].status == "failed" and "the store is gone" in by["forecast"].note
    assert by["documents"].status == "done"
    minimum, analyst = [t for t in w.tasks if t.round == 1 and t.agent == "sales"]
    assert minimum.status == "done"                    # the standard splits, by code
    assert (analyst.status, analyst.note) == ("skipped", "Already measured by another task.")
    assert w.status == "done"            # a failure is not a cap: the answer is complete


def test_a_slow_task_is_cut_off_and_the_answer_is_partial(monkeypatch) -> None:
    monkeypatch.setenv("INVESTIGATE_TASK_SECONDS", "1")
    release = threading.Event()

    def slow(run: Any, task: Any) -> Result:
        release.wait(5)
        run.board.step(task, "a late step")
        return Result(task.id, "done")
    monkeypatch.setattr(run_task, "documents", slow)
    t0 = time.perf_counter()
    a = ask(JUNE, investigator(dec_planner(), docs=documents(None)))
    assert time.perf_counter() - t0 < 4
    w = WireInvestigation.model_validate(a.investigation)
    docs = next(t for t in w.tasks if t.agent == "documents")
    assert docs.status == "failed" and "did not finish within 1 s" in docs.note
    assert w.status == "partial" and any("Documents" in u for u in w.unfinished)
    assert next(t for t in w.tasks if t.agent == "sales").status == "done"
    release.set()
    time.sleep(0.2)
    assert "a late step" not in docs.steps          # the late result is ignored


def test_the_call_cap_gives_a_partial_answer_written_by_code(monkeypatch) -> None:
    monkeypatch.setenv("INVESTIGATE_MAX_CALLS", "1")
    p = dec_planner()
    a = ask(JUNE, investigator(p, docs=documents(RoleFake(RagAnswer=[rag()]))))
    w = WireInvestigation.model_validate(a.investigation)
    assert a.answer_mode == "code" and w.status == "partial"
    assert w.model_calls == 1 and p.asked == ["Plan"]
    assert any("summary" in u for u in w.unfinished)
    assert a.text.startswith("Total units sold fell from 14,973 in May 2013 to 9,662 in June "
                             "2013 (-5,311, -35.5%).")
    minimum, analyst = [t for t in w.tasks if t.round == 1 and t.agent == "sales"]
    # the cap stops the analyst's model; the standard splits ran anyway (code, no model call)
    assert minimum.steps == ["by channel", "by product category", "by sales territory group"]
    assert analyst.steps[0] == ("no added splits (the model's picks failed; the standard splits "
                                "stand)")


def test_a_summary_with_a_cause_word_is_repaired_then_replaced_by_code() -> None:
    bad = summary("Total sales fell by 3,322,795 because reseller data ends.")
    worse = summary("Total sales fell by 3,500,000.")
    p = dec_planner(Summary=[bad, worse])
    a = ask(DEC, investigator(p, docs=documents(RoleFake(RagAnswer=[rag(), rag()]))))
    assert a.answer_mode == "code"
    repair = p.calls("Summary")[1]["messages"][0]["content"]
    assert "REPAIR" in repair and "'because'" in repair
    assert "because" not in a.text and a.check["ok"] is True
    assert a.text.startswith("Data gap:")                 # code's verdict leads, always


def test_the_cause_word_rule() -> None:
    from agentic_reporting.agents.investigation import playbook
    words = playbook.load().rules.cause_words
    for bad in ("Sales fell because reseller data ends.", "The fall was driven by Reseller.",
                "Due to the promotion, sales rose.", "The promotion led to the rise.",
                "Thanks to Touring Bikes sales rose.", "As a result of the gap, sales fell.",
                "The promotion caused it."):
        assert checker.cause_problems(bad, words), bad
    for ok in ("Reseller accounts for 102.8% of the fall.",
               "Two promotions ran at the same time.", "The rise coincided with a promotion."):
        assert checker.cause_problems(ok, words) == [], ok


def test_progress_updates_follow_the_contract() -> None:
    updates: list[tuple[str, dict]] = []
    stages: list[tuple[str, str, str | None]] = []
    lock = threading.Lock()

    def on_update(kind: str, data: dict) -> None:
        with lock:
            updates.append((kind, data))

    def on_stage(event: str, name: str) -> None:
        with lock:
            stages.append((event, name, progress.current_task()))
    docs_p = RoleFake(RagAnswer=[rag(RESELLER_NOTE), rag(RESELLER_NOTE)])
    with progress.reporting(on_stage), progress.updates(on_update):
        a = ask(DEC, investigator(dec_planner(), docs=documents(docs_p)))
    assert a.route == "investigate"
    dumps = [WireInvestigation.model_validate(d) for k, d in updates if k == "investigation"]
    assert dumps[0].status == "running" and dumps[-1].status == "done"
    assert dumps[-1].model_dump() == a.investigation
    started = [d["task_id"] for k, d in updates if k == "task_started"]
    finished = [d["task_id"] for k, d in updates if k == "task_finished"]
    assert sorted(started) == sorted(finished) and len(started) >= 3
    for tid in set(started):
        first_start = next(i for i, (k, d) in enumerate(updates)
                           if k == "task_started" and d["task_id"] == tid)
        last_end = max(i for i, (k, d) in enumerate(updates)
                       if k == "task_finished" and d["task_id"] == tid)
        assert first_start < last_end
    picks = [s for s in stages if s[1] == "pick_cuts"]
    # tagged with their task: the analyst's (t2); round 1's minimum (t1) picks nothing
    assert picks and all(t == "t2" for _, _, t in picks)
    assert ("started", "plan", None) in stages


def test_no_updates_are_built_without_a_listener(monkeypatch) -> None:
    from agentic_reporting.agents.investigation import run as runmod
    built = []
    real = runmod.Board.wire

    def counting(self: Any, meter: Any = None) -> Any:
        built.append(1)
        return real(self, meter)
    monkeypatch.setattr(runmod.Board, "wire", counting)
    ask(JUNE, investigator(dec_planner(), docs=documents(RoleFake(RagAnswer=[rag(), rag()]))))
    assert len(built) == 1                   # one final state for the record and the answer


def test_a_failed_record_write_never_breaks_the_answer(capsys) -> None:
    class Broken(MemoryStore):
        def put(self, *a: Any, **k: Any) -> bool:
            raise OSError("disk full")
    a = ask(JUNE, investigator(dec_planner(), docs=documents(RoleFake(RagAnswer=[rag(), rag()])),
                               store=Broken()))
    assert a.status == "answered" and a.route == "investigate"
    assert "investigate_record_failed" in capsys.readouterr().out


def test_every_log_line_of_a_run_carries_its_trace_id(capsys) -> None:
    import json
    a = ask(JUNE, investigator(dec_planner(), docs=documents(RoleFake(RagAnswer=[rag(), rag()])),
                               store=MemoryStore()))
    inv_id = a.investigation["id"]
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]
    run_lines = [x for x in lines if str(x.get("event", "")).startswith("investigate_")]
    assert len(run_lines) >= 6 and {x["trace"] for x in run_lines} == {inv_id}


def test_gaps_are_computed_from_each_sources_dates() -> None:
    from investigate_helpers import gate_for
    g = gate_for(DEC)
    got = graph.gaps(g.scope, g.periods, AW)
    assert [(x.source, x.period, x.missing_days, x.period_days) for x in got] == [
        ("Reseller", "a", 1, 30), ("Reseller", "b", 31, 31)]


def test_data_notes_are_plain_one_per_gap_material_first() -> None:
    from investigate_helpers import gate_for

    from agentic_reporting.agents.investigation.lines import gap_notes
    from agentic_reporting.agents.investigation.run import Gap
    pp = gate_for(DEC).periods
    got = gap_notes([Gap("Reseller", "a", 1, 30, last="2013-11-29"),
                     Gap("Reseller", "b", 31, 31, last="2013-11-29"),
                     Gap("Reseller", "b", 31, 31, last="2013-11-29")], pp, 0.1)
    assert got == [
        "December 2013 has no reseller data: reseller data ends on 29 November 2013 (31 of 31 "
        "days missing).",
        "November 2013 is missing its last day of reseller data (1 of 30 days); the comparison "
        "keeps the full month."]
    assert gap_notes([Gap("Internet", "b", 10, 31, first="2013-12-11")], pp, 0.1) == [
        "December 2013 is missing 10 of its 31 days of internet data: internet data starts on "
        "11 December 2013 (10 of 31 days missing)."]


def test_stops_names_the_source_and_where_its_data_stops() -> None:
    from investigate_helpers import gate_for

    from agentic_reporting.agents.investigation.lines import stops
    g = gate_for(DEC)
    assert stops(graph.gaps(g.scope, g.periods, AW), g.periods) == (
        "reseller data stops inside November 2013")
    assert stops([], g.periods) == ""


def test_a_sign_after_a_direction_word_is_dropped() -> None:
    from agentic_reporting.agents.investigation.writer import plain_signs
    assert (plain_signs("Total sales fell by -3,322,795 (-63.9%).")
            == "Total sales fell by 3,322,795 (-63.9%).")
    assert plain_signs("Sales rose by +3,008,385.") == "Sales rose by 3,008,385."
    assert plain_signs("a change of -3,322,795") == "a change of -3,322,795"      # no direction word


def test_stages_are_honest_one_per_unit_of_work() -> None:
    """The SQL of an investigation is compiled by code: no "write_sql" / "run_sql" stage (that
    reads as a model writing SQL). One "measure" before the plan, one "run_cut" per cut."""
    stages: list[tuple[str, str, str | None]] = []
    lock = threading.Lock()

    def on_stage(event: str, name: str) -> None:
        with lock:
            stages.append((event, name, progress.current_task()))
    docs_p = RoleFake(RagAnswer=[rag(RESELLER_NOTE), rag(RESELLER_NOTE)])
    with progress.reporting(on_stage):
        a = ask(DEC, investigator(dec_planner(), docs=documents(docs_p)))
    assert a.route == "investigate"
    started = [(n, t) for e, n, t in stages if e == "started"]
    assert not {n for n, _ in started} & {"write_sql", "run_sql", "run_sql_earlier"}
    assert [n for n, t in started if t is None] == [
        "understand", "measure", "plan", "follow_up", "write_answer", "check"]
    # t1, round 1's minimum: three cuts, no model; t2, the analyst: its picks were measured
    # already (skipped, no run_cut), then its drill-down pick; t4, documents
    assert [n for n, t in started if t == "t1"] == ["run_cut", "run_cut", "run_cut"]
    assert [n for n, t in started if t == "t2"] == ["pick_cuts", "pick_drills"]
    assert [n for n, t in started if t == "t4"] == ["write_answer", "check"]
    assert sorted(n for e, n, _ in stages if e == "finished") == sorted(n for n, _ in started)


def test_a_state_equal_to_the_last_one_sent_is_not_sent_again() -> None:
    from agentic_reporting.agents.investigation.run import Board
    sent: list[dict] = []
    b = Board("inv-1", DEC)

    class Meter:
        def __init__(self) -> None:
            self.ms, self.cost = 0, 0.0

        def to_dict(self) -> dict:
            self.ms += 7
            self.cost += 0.001
            return {"model_calls": 1, "cost_usd": self.cost, "ms": self.ms}
    m = Meter()
    with progress.updates(lambda kind, data: sent.append(data)):
        b.publish(m)
        b.publish(m)                     # only the time and the cost moved: not sent
        assert len(sent) == 1
        b.status = "running"
        b.publish(m)                     # a real change: sent
        assert [d["status"] for d in sent] == ["planning", "running"]
        b.publish(wire=b.wire(m))        # the final state: always sent, even when equal
    assert len(sent) == 3 and sent[-1]["status"] == "running"
    b.publish(m)                         # nobody listening: nothing built, nothing sent
    assert len(sent) == 3


def test_an_investigation_sends_no_two_equal_states_in_a_row() -> None:
    updates: list[dict] = []
    lock = threading.Lock()

    def on_update(kind: str, data: dict) -> None:
        if kind == "investigation":
            with lock:
                updates.append({k: v for k, v in data.items() if k not in ("ms", "cost_usd")})
    docs_p = RoleFake(RagAnswer=[rag(RESELLER_NOTE), rag(RESELLER_NOTE)])
    with progress.updates(on_update):
        a = ask(DEC, investigator(dec_planner(), docs=documents(docs_p)))
    assert updates and all(x != y for x, y in zip(updates, updates[1:], strict=False))
    assert updates[-1] == {k: v for k, v in a.investigation.items()
                           if k not in ("ms", "cost_usd")}


def _graph_answer_stub(asked: list[str]) -> Any:
    from agentic_reporting.agents.sales_chat.chat import ChatAnswer

    def stub(q: str, idx: Any, graph: Any, db: Any) -> Any:
        asked.append(q)
        return ChatAnswer("answered", q, "4 found", route="graph", cypher="MATCH (s) RETURN s",
                          columns=["Product category", "Product subcategory"],
                          rows=[["Bikes", "Mountain Bikes"], ["Bikes", "Road Bikes"],
                                ["Bikes", "Touring Bikes"]])
    return stub


def test_round2_adds_the_playbook_minimum_and_says_who_added_it(monkeypatch) -> None:
    """The follow-up model asked for nothing; with a knowledge graph, code adds the document
    search AND "what belongs to" the biggest mover the graph can expand (Bikes: Reseller, the
    biggest, is a channel), each marked on the plan."""
    from agentic_reporting.agents.sales_chat import graph_chat
    asked: list[str] = []
    monkeypatch.setattr(graph_chat, "graph_answer", _graph_answer_stub(asked))
    docs_p = RoleFake(RagAnswer=[rag(RESELLER_NOTE), rag(RESELLER_NOTE)])
    g = graph_chat.Graph(backend=None, provider=RoleFake())
    a = ask(DEC, investigator(dec_planner(), docs=documents(docs_p), graph=g))
    w = WireInvestigation.model_validate(a.investigation)
    r2 = [t for t in w.tasks if t.round == 2]
    assert [(t.agent, t.ask, t.status) for t in r2] == [
        ("documents", "Were promotions or data notes recorded for the top movers?", "done"),
        ("sales", "How much of the change in Reseller was sold under each promotion type?", "done"),
        ("relationships", "What belongs to Bikes?", "done")]
    assert r2[0].note == "added by the playbook rule (a document search on the top movers' names)"
    assert r2[2].note.startswith("added by the playbook rule (what belongs to the biggest mover")
    assert asked == ["Which product subcategories are in the Bikes category?"]
    rel = next(f for f in w.findings if f.agent == "relationships")
    assert rel.lines == ["Bikes holds these product subcategories: Mountain Bikes, Road Bikes, "
                         "Touring Bikes."]
    assert not any(c.isdigit() for c in rel.lines[0])          # names only, no numbers


def test_round2_adds_no_relationships_task_without_a_graph_or_when_the_model_asked() -> None:
    docs_p = RoleFake(RagAnswer=[rag(RESELLER_NOTE), rag(RESELLER_NOTE)])
    a = ask(DEC, investigator(dec_planner(), docs=documents(docs_p)))
    w = WireInvestigation.model_validate(a.investigation)
    assert [t.agent for t in w.tasks if t.round == 2] == ["documents", "sales"]


def test_the_model_asking_for_relationships_gets_no_second_one(monkeypatch) -> None:
    from agentic_reporting.agents.sales_chat import graph_chat
    asked: list[str] = []
    monkeypatch.setattr(graph_chat, "graph_answer", _graph_answer_stub(asked))
    p = dec_planner(FollowUp=[follow(("relationships", "Bikes", "What is in Bikes?"))])
    g = graph_chat.Graph(backend=None, provider=RoleFake())
    docs_p = RoleFake(RagAnswer=[rag(RESELLER_NOTE), rag(RESELLER_NOTE)])
    a = ask(DEC, investigator(p, docs=documents(docs_p), graph=g))
    w = WireInvestigation.model_validate(a.investigation)
    r2 = [(t.agent, t.note) for t in w.tasks if t.round == 2]
    assert r2[:2] == [("relationships", ""), ("documents", "added by the playbook rule (a "
                                                           "document search on the top movers' "
                                                           "names)")]
    assert [a for a, _ in r2].count("relationships") == 1


def _q1_planner(**over: Any) -> RoleFake:
    scripts = dict(Plan=[plan(("sales", "Which products account for the rise?"),
                              ("documents", "What promotions ran?"))],
                   CutPicks=[cuts("product_category")],
                   DrillPicks=[drills(("product category: Bikes", "product_subcategory"))],
                   FollowUp=[follow(("documents", "Touring Bikes", "Any Touring promotions?"))],
                   Summary=[summary("Touring Bikes accounts for 103.7% of Bikes' rise. Inside "
                                    "Touring Bikes, No Discount accounts for 62.4% of its rise "
                                    "and New Product for 26.3%.")])
    scripts.update(over)
    return RoleFake(**scripts)


def test_a_promotion_at_the_same_time_is_tested_by_a_split_by_promotion_type(tmp_path) -> None:
    """The real Q1 story offline: Touring promotions ran, so code splits the biggest mover
    (Touring Bikes, from the drill-down inside Bikes) by promotion type, with no model call."""
    from agentic_reporting.agents.sales_chat.rag import FakeRagProvider
    p = _q1_planner()
    a = ask(Q1, investigator(p, docs=documents(FakeRagProvider(), indexed=True)))
    w = WireInvestigation.model_validate(a.investigation)
    split = [t for t in w.tasks if t.round == 2 and t.agent == "sales"]
    assert len(split) == 1 and split[0].status == "done"
    assert split[0].ask == "How much of the change in Touring Bikes was sold under each promotion type?"
    assert split[0].note.startswith("added by the playbook rule (a promotion ran at the same time")
    assert split[0].steps == ["by promotion type, inside Touring Bikes"]
    assert p.asked.count("CutPicks") == 1                      # the preset cut asked no model
    f = next(f for f in w.findings if f.task_id == split[0].id)
    assert f.checked is True and f.lines[1].startswith("No Discount: ")
    shares = {r[0]: r[-1] for r in f.table.rows}
    assert shares == {"No Discount": 62.4, "New Product": 26.3, "Volume Discount": 11.3}
    given = p.calls("Summary")[0]["messages"][0]["content"]       # the writer's code lines
    assert ("- Inside Touring Bikes by promotion type: No Discount 62.4% of Touring Bikes' rise, "
            "New Product 26.3%, Volume Discount 11.3%.") in given
    assert a.answer_mode == "model", a.check
    assert a.text.endswith("Inside Touring Bikes, No Discount accounts for 62.4% of its rise "
                           "and New Product for 26.3%.")


def test_no_promotion_split_without_an_eligible_promotion_or_an_allowed_cut(monkeypatch,
                                                                          tmp_path) -> None:
    from agentic_reporting.agents.investigation import planner
    from agentic_reporting.agents.investigation.planner import round_two_tasks
    from agentic_reporting.agents.sales_chat.rag import FakeRagProvider
    monkeypatch.setattr(round_two_tasks, "promotions_eligible", lambda run: False)
    a = ask(Q1, investigator(_q1_planner(), docs=documents(FakeRagProvider(), indexed=True)))
    w = WireInvestigation.model_validate(a.investigation)
    assert not any(t.round == 2 and t.agent == "sales" for t in w.tasks)
    monkeypatch.undo()
    for module in (planner, round_two_tasks):        # each looks the cuts up under its own name
        monkeypatch.setattr(module, "_drill_cuts", lambda run, cut, member: ["product_model"])
    a = ask(Q1, investigator(_q1_planner(), docs=documents(FakeRagProvider(), indexed=True)))
    w = WireInvestigation.model_validate(a.investigation)
    assert not any(t.round == 2 and t.agent == "sales" for t in w.tasks)


def test_june_has_no_promotion_so_no_split() -> None:
    a = ask(JUNE, investigator(dec_planner(), docs=documents(RoleFake(RagAnswer=[rag(), rag()]))))
    w = WireInvestigation.model_validate(a.investigation)
    assert not any("promotion type" in t.note for t in w.tasks)


def test_the_headline_is_code_written_with_plain_period_names() -> None:
    from investigate_helpers import make_run

    from agentic_reporting.agents.investigation.lines import Lines, plain_period
    from agentic_reporting.agents.investigation.plan import Period
    run = make_run(Q1, RoleFake())
    assert writer.headline(run, Lines(run.scope)) == (
        "Reseller sales rose from 7,534,276 in Q4 2012 to 10,542,661 in Q1 2013 "
        "(+3,008,385, +39.9%).")
    ratio = make_run("Why did gross margin percent change in Q1 2013?", RoleFake())
    assert writer.headline(ratio, Lines(ratio.scope)) == (
        "Gross margin fell from 8.1% in Q4 2012 to 4.4% in Q1 2013 (-3.7 points).")
    assert plain_period(Period(start="2013-11-01", end="2013-11-20", label="x", grain="day")) == (
        "1 November 2013 to 20 November 2013")


def test_the_split_runs_once_inside_the_models_own_drill_into_the_same_mover() -> None:
    """Real run (15 Dec 2026): the model asked to split Reseller itself and the rule added the
    same split again. Now the rule requires the split of the model's task instead."""
    p = dec_planner(FollowUp=[follow(("sales", "Reseller", "Split Reseller further"))],
                    CutPicks=[cuts("channel", "product_category"), cuts("product_category")])
    docs_p = RoleFake(RagAnswer=[rag(RESELLER_NOTE), rag(RESELLER_NOTE)])
    a = ask(DEC, investigator(p, docs=documents(docs_p)))
    w = WireInvestigation.model_validate(a.investigation)
    sales2 = [t for t in w.tasks if t.round == 2 and t.agent == "sales"]
    assert len(sales2) == 1 and sales2[0].ask == "Split Reseller further"
    assert sales2[0].steps == ["by promotion type, inside Reseller",
                               "by product category, inside Reseller"]
    assert sales2[0].note == "the playbook rule added the split by promotion type"


def _june(second: str) -> RoleFake:
    """June: round 1 splits by product category and drills Components by subcategory; round 2
    asks to split Components again, picking ``second``."""
    return RoleFake(Plan=[plan(*STANDARD_TASKS)],
                    CutPicks=[cuts("product_category"), cuts(*second.split(","))],
                    DrillPicks=[drills(("product category: Components", "product_subcategory"))],
                    FollowUp=[follow(("sales", "Components", "Split Components further"))],
                    Summary=[summary("Components accounts for 35.0% of the fall.")])


def test_a_repeated_measurement_is_skipped_not_run_again() -> None:
    a = ask(JUNE, investigator(_june("product_subcategory"),
                               docs=documents(RoleFake(RagAnswer=[rag(), rag()]))))
    w = WireInvestigation.model_validate(a.investigation)
    t2 = next(t for t in w.tasks if t.round == 2 and t.agent == "sales")
    assert (t2.status, t2.note, t2.steps) == ("skipped", "Already measured in round 1.", [])
    assert not [f for f in w.findings if f.task_id == t2.id]
    inside = [f.title for f in w.findings if "inside Components" in f.title]
    assert inside == ["Total units sold by product subcategory, inside Components"]   # once


def test_a_drill_one_level_deeper_still_runs() -> None:
    a = ask(JUNE, investigator(_june("product_subcategory,product_model"),
                               docs=documents(RoleFake(RagAnswer=[rag(), rag()]))))
    w = WireInvestigation.model_validate(a.investigation)
    t2 = next(t for t in w.tasks if t.round == 2 and t.agent == "sales")
    assert t2.status == "done" and t2.steps == ["by product model, inside Components"]


def test_a_round2_ask_word_for_word_from_round1_is_repaired() -> None:
    p = _june("product_model")
    p.fakes["FollowUp"].scripted = [
        follow(("sales", "Components", "Which channels account for the change?")),
        follow(("sales", "Components", "Split Components further"))]
    ask(JUNE, investigator(p, docs=documents(RoleFake(RagAnswer=[rag(), rag()]))))
    repair = p.calls("FollowUp")[1]["messages"][0]["content"]
    assert "repeats a first-round task word for word" in repair


def test_the_same_relationships_question_is_not_asked_twice(monkeypatch) -> None:
    from investigate_helpers import make_run

    from agentic_reporting.agents.investigation.tasks import Task
    from agentic_reporting.agents.sales_chat import graph_chat
    asked: list[str] = []
    monkeypatch.setattr(graph_chat, "graph_answer", _graph_answer_stub(asked))
    run = make_run(Q1, RoleFake())
    run.graph = object()
    tasks = [Task(id=f"t{i}", agent="relationships", ask="What belongs to Bikes?", round=2,
                  mover="Bikes", mover_cut="product_category") for i in (1, 2)]
    first, second = (agents.execute(run, t) for t in tasks)
    assert first.status == "done" and len(asked) == 1
    assert (second.status, second.note, second.found) == (
        "skipped", "Already answered in this investigation.", [])


def test_a_cause_word_in_an_ask_is_repaired_once() -> None:
    p = dec_planner(Plan=[plan(("sales", "What drove the fall?"), ("documents", "What ran?")),
                          plan(("sales", "Where does the fall sit?"), ("documents", "What ran?"))])
    docs_p = RoleFake(RagAnswer=[rag(RESELLER_NOTE), rag(RESELLER_NOTE)])
    a = ask(DEC, investigator(p, docs=documents(docs_p)))
    repair = p.calls("Plan")[1]["messages"][0]["content"]
    assert "states a cause ('drove')" in repair
    w = WireInvestigation.model_validate(a.investigation)
    assert w.plan_source == "planner" and w.tasks[1].ask == "Where does the fall sit?"


def test_a_cause_word_left_after_the_repair_takes_the_catalogue_ask_for_that_task_only() -> None:
    bad = plan(("sales", "What drove the fall?"), ("documents", "What promotions ran?"))
    p = dec_planner(Plan=[bad, bad])
    docs_p = RoleFake(RagAnswer=[rag(RESELLER_NOTE), rag(RESELLER_NOTE)])
    a = ask(DEC, investigator(p, docs=documents(docs_p)))
    w = WireInvestigation.model_validate(a.investigation)
    assert w.plan_source == "planner"                          # not the whole standard plan
    sales, docs = w.tasks[1], w.tasks[2]                       # w.tasks[0]: the minimum
    assert sales.ask == "Which parts of the business account for the change?"
    assert sales.note.startswith("ask reworded by the playbook rule")
    assert docs.ask == "What promotions ran?" and "reworded" not in docs.note


def test_a_cause_word_in_a_follow_up_ask_is_reworded_after_one_repair() -> None:
    bad = follow(("documents", "Reseller", "What caused the Reseller drop?"))
    p = dec_planner(FollowUp=[bad, bad])
    docs_p = RoleFake(RagAnswer=[rag(RESELLER_NOTE), rag(RESELLER_NOTE)])
    a = ask(DEC, investigator(p, docs=documents(docs_p)))
    assert "states a cause ('caused')" in p.calls("FollowUp")[1]["messages"][0]["content"]
    w = WireInvestigation.model_validate(a.investigation)
    t = next(t for t in w.tasks if t.round == 2 and t.agent == "documents")
    assert t.ask == "Were promotions or data notes recorded for the top movers?"
    assert t.note.startswith("ask reworded by the playbook rule")
    assert not any("caus" in x.ask.lower() or "drove" in x.ask.lower() for x in w.tasks)
