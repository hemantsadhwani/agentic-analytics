"""Who may read what a long investigation found (ADR-0049): a source nobody can look up is nobody's, a
past case narrows the answer whatever came of its test, and the documents are part of the version."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from investigate_helpers import AW, RoleFake
from long_helpers import FALL, NOW, World, remember_queries

from agentic_reporting.chat import documents_for
from agentic_reporting.investigate import agents
from agentic_reporting.long_investigation import answer, data
from agentic_reporting.long_investigation.access import KEPT_SECONDS
from agentic_reporting.long_investigation.cases import Case, Place
from agentic_reporting.long_investigation.choose import PAST_NOTE
from agentic_reporting.long_investigation.desk import NotFound
from agentic_reporting.long_investigation.records import iso

pytestmark = [pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite"),
              pytest.mark.filterwarnings("ignore::UserWarning")]
DECEMBER = "Why did total sales fall in December 2013?"            # its answer quotes a data note
SAME = "Why did Bikes sales in Europe drop in June 2012?"


@pytest.fixture(autouse=True, scope="module")
def _quick() -> Any:
    with pytest.MonkeyPatch.context() as patch:
        remember_queries(patch)
        yield


def with_documents(readers: str = "sales") -> World:
    """The sales data is open to all, every document only to ``readers``."""
    planner = RoleFake()
    docs = documents_for(AW, "retrieve", planner, "fake")
    for chunk in docs.chunks:
        chunk.meta = {**(chunk.meta or {}), "readers": [readers]}
    return World(planner=planner, docs=docs)


def before(world: World, name: str, do: Any) -> None:
    plain, done = world.machine.invoke, []

    def invoke(payload: dict[str, Any]) -> dict[str, Any]:
        if payload["step"] == name and not done:
            done.append(1)
            do()
        return plain(payload)

    world.machine.invoke = invoke


def a_case(name: str, **changes: Any) -> Case:
    base = dict(id=name, owner="u:zoe", question=FALL, metric="total_sales", metric_label="Total sales",
                periods=["May 2012", "June 2012"], direction="fall",
                place=Place(cut="sales_territory_country", part="United Kingdom"), readers=["sales"],
                found_at=iso(NOW), expires_at=iso(NOW + 86400))
    return Case(**{**base, **changes})


def test_an_answer_that_quotes_a_document_is_for_the_readers_of_the_document() -> None:
    world = with_documents()
    job = world.start(question=DECEMBER)
    world.run(job)
    assert "data note" in world.answer(job)["text"] and world.answer(job)["readers"] == ["sales"]
    with pytest.raises(NotFound):                      # an approver, but never one of the readers
        world.view("dina", job)


@pytest.mark.parametrize("step", ["check", "save", "choose", "write", "ask"])
def test_a_right_to_the_documents_lost_after_they_were_read_stops_it(step: str) -> None:
    """The words were found with the right; without it nobody may write them into an answer."""
    world = with_documents()
    job = world.start(question=DECEMBER)
    do = lambda: world.directory.people.update(asha=frozenset())  # noqa: E731
    if step == "choose":                                # the second round's: the first one read nothing yet
        before(world, "save", lambda: before(world, "choose", do))
    else:
        before(world, step, do)
    world.run(job)
    assert world.progress(job)["readers"] == ["sales"] and world.progress(job)["status"] == "stopped"
    world.now += KEPT_SECONDS
    seen = world.view("asha", job)
    assert seen.answer is None and seen.tasks == []


def test_a_document_that_is_gone_when_its_words_are_kept_is_nobodys(monkeypatch: Any) -> None:
    world = with_documents("all")
    real = agents.execute

    def execute(run: Any, task: Any) -> Any:
        out = real(run, task)
        if task.agent == "documents":
            run.docs.chunks[:] = [chunk for chunk in run.docs.chunks if chunk.id not in
                                  {source.id for found in out.found for source in found.wire.sources}]
        return out

    monkeypatch.setattr(agents, "execute", execute)
    monkeypatch.setattr("agentic_reporting.long_investigation.bench.Bench.version",
                        lambda self: {"warehouse": "w", "forecasts": "none", "documents": "same"})
    job = world.start(question=DECEMBER)
    world.run(job)
    assert world.progress(job)["readers"] == ["-"] and world.progress(job)["status"] == "stopped"


def test_a_new_version_of_a_document_stops_the_job() -> None:
    world = with_documents("all")
    job = world.start(question=DECEMBER)

    def another_text() -> None:
        chunks = world.bench.investigator.docs.chunks
        next(chunk for chunk in chunks if chunk.id.startswith("data_note:")).text += " Changed."

    before(world, "check", another_text)
    world.run(job)
    progress = world.progress(job)
    assert progress["status"] == "stopped" and "the promotions and data notes" in progress["why"]


def test_the_version_of_the_documents_is_their_text_not_their_order() -> None:
    docs = documents_for(AW, "retrieve", RoleFake(), "fake")
    notes = [chunk for chunk in docs.chunks if chunk.id.startswith("data_note:")]

    def version(chunks: list[Any]) -> str:
        return data.version_of(AW, None, SimpleNamespace(chunks=chunks))["documents"]
    assert version(notes) == version(notes[::-1]) != version(notes[1:])


def test_the_answer_says_that_the_graph_has_no_version() -> None:
    def said(agent: str, status: str) -> str:
        wire = type("Wire", (), {"agent": agent, "status": status})()
        step = type("Step", (), {"job": type("Job", (), {"asked_at": iso(NOW)})()})()
        run = type("Run", (), {"anchor": "2013-11-29"})()
        return " ".join(answer._made_on(step, run, [type("Found", (), {"wire": wire})()]))
    assert "the graph has no version" in said("relationships", "ok")
    assert "graph" not in said("relationships", "nothing") and "graph" not in said("documents", "ok")


# --- past cases -------------------------------------------------------------------------------------------

def test_a_case_narrows_the_answer_even_when_its_test_failed(monkeypatch: Any) -> None:
    """The person is told that a similar case was tested, so the answer is for the case's readers."""
    world = World()
    world.cases.save(a_case("c1"))
    real = agents.execute

    def execute(run: Any, task: Any) -> Any:
        if task.added_by == PAST_NOTE:
            raise TimeoutError("the warehouse did not answer")
        return real(run, task)

    monkeypatch.setattr(agents, "execute", execute)
    job = world.start(question=SAME)
    world.run(job)
    asks = [task.ask for task in world.view("asha", job).tasks]
    assert any(ask.startswith("Does the part a similar past case") for ask in asks)
    assert world.answer(job)["readers"] == ["sales"]
    with pytest.raises(NotFound):
        world.view("dina", job)


@pytest.mark.parametrize("rows", ["deleted", "expired"])
def test_cases_that_are_gone_take_nobodys_place_and_leave_the_index(rows: str) -> None:
    world = World()
    for number in range(30):                            # as near as the good one, and before it by name
        old = {"expires_at": iso(NOW - 1)} if rows == "expired" else {}
        world.cases.save(a_case(f"a{number:02d}", **old))
        if rows == "deleted":
            world.raw_store.delete("org", "past_case", f"a{number:02d}")
    world.cases.save(a_case("z"))
    assert [case.id for case in world.cases.similar(FALL, "total_sales", {"sales"})] == ["z"]
    assert set(world.vectors._rows) == {"z"}


# --- what is said is checked --------------------------------------------------------------------------------

@pytest.mark.parametrize("added", ["It was 4,711 more.", "Sales rose in 2009."])
def test_a_wrong_sentence_of_the_code_itself_fails_the_check(added: str, monkeypatch: Any) -> None:
    monkeypatch.setattr(answer, "_past_case_lines", lambda past, similar: [added])
    world = World()
    job = world.start()
    world.run(job)
    assert world.progress(job)["status"] == "failed"
