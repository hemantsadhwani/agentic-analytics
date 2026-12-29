"""One investigation is one trace (ADR-0037), offline: the planner, every agent's task on its own
thread, the tools, the writer and every model call hang under the sales assistant's root span,
and the trace agrees with the run record on what ran."""

from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("opentelemetry.sdk")

from investigate_helpers import (  # noqa: E402
    AW,
    DEC,
    JUNE,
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
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (  # noqa: E402
    InMemorySpanExporter,
)
from opentelemetry.trace import StatusCode  # noqa: E402

from agentic_reporting.agents.investigation.agents import run_task  # noqa: E402
from agentic_reporting.agents.investigation.tasks import Result  # noqa: E402
from agentic_reporting.agents.investigation.wire import WireInvestigation  # noqa: E402
from agentic_reporting.core import tracing  # noqa: E402
from agentic_reporting.core.store.memory import MemoryStore  # noqa: E402

pytestmark = [pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite"),
              pytest.mark.filterwarnings("ignore::UserWarning")]

ROOT = "invoke_agent sales-assistant"
GOOD_DEC = ("Total sales fell by 3,322,795. Reseller accounts for 102.8% of the fall, while "
            "Internet moved the other way.")


@pytest.fixture
def spans():
    exporter = InMemorySpanExporter()
    tracing.set_exporter(exporter)
    yield lambda: list(exporter.get_finished_spans())
    tracing.reset()


def planner() -> Any:
    """The scripted planner, wrapped as ``providers.get_provider`` wraps the real one."""
    return tracing.wrap(RoleFake(
        Plan=[plan(*STANDARD_TASKS)], CutPicks=[cuts("channel", "product_category")],
        DrillPicks=[drills()], FollowUp=[follow()], Summary=[summary(GOOD_DEC)]))


def ancestors(span: Any, by_id: dict[int, Any]) -> list[str]:
    out = []
    while span.parent is not None:
        span = by_id[span.parent.span_id]
        out.append(span.name)
    return out


def test_one_investigation_is_one_trace_that_agrees_with_the_run_record(spans, capsys) -> None:
    import json
    store = MemoryStore()
    docs_p = tracing.wrap(RoleFake(RagAnswer=[rag(RESELLER_NOTE), rag(RESELLER_NOTE)]))
    a = ask(DEC, investigator(planner(), docs=documents(docs_p), store=store))
    assert (a.status, a.route) == ("answered", "investigate")
    w = WireInvestigation.model_validate(a.investigation)

    got = spans()
    by_id = {s.context.span_id: s for s in got}
    assert len({s.context.trace_id for s in got}) == 1            # ONE trace, threads included
    (root,) = [s for s in got if s.name == ROOT]
    assert root.parent is None
    assert root.attributes["aref.investigation"] == w.id          # the trace names its record
    assert root.attributes["aref.route"] == "investigate"
    assert root.attributes["aref.score.answered"] == 1

    # the planner twice (the plan, then the follow-up) and the writer once
    planners = [s for s in got if s.name == "invoke_agent planner"]
    assert sorted(s.attributes["aref.round"] for s in planners) == [1, 2]
    (writer,) = [s for s in got if s.name == "invoke_agent writer"]
    assert writer.attributes["aref.answer_mode"] == a.answer_mode
    assert writer.attributes["aref.check_ok"] is True

    # one span per task that ran (the run's own log says which), named by its agent, each a
    # child of the root; a task the plan skipped never ran, so it has no span
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]
    ran = sorted(x["task"] for x in lines if x.get("event") == "investigate_task_started")
    tasks = [s for s in got if "aref.task" in s.attributes]
    assert sorted(s.attributes["aref.task"] for s in tasks) == ran
    assert len(ran) >= 4 and set(ran) < {t.id for t in w.tasks}
    for s in tasks:
        task = next(t for t in w.tasks if t.id == s.attributes["aref.task"])
        assert s.name == f"invoke_agent {task.agent}"
        assert s.attributes[tracing.AGENT_NAME] == task.agent
        assert s.attributes["aref.status"] == task.status and s.attributes["aref.round"] == task.round
        assert s.parent.span_id == root.context.span_id

    # the governed SQL runs as a tool inside a sales task (this fixture has no document index,
    # so no document search runs; with one, it is ``execute_tool document_search``)
    sql = [s for s in got if s.name == "execute_tool governed_sql"]
    assert sql and any("invoke_agent sales" in ancestors(s, by_id) for s in sql)
    assert all(s.attributes[tracing.TOOL_NAME] == "governed_sql" for s in sql)

    # every model call of the run is a span, and no other: the trace and the record agree
    calls = [s for s in got if s.attributes.get(tracing.OPERATION) == "chat"]
    assert len(calls) == w.model_calls == store.get("org", "investigation", w.id)["model_calls"]
    assert all(s.attributes[tracing.INPUT_TOKENS] > 0 and tracing.COST in s.attributes
               for s in calls)
    assert {s.attributes["aref.schema"] for s in calls} >= {"Plan", "Summary", "RagAnswer"}
    assert not [s for s in got if tracing.INPUT in s.attributes]   # no question or prompt text
    # each call names its prompt, and the team as its agent, also with the sales chat's prompt
    assert {s.attributes["gen_ai.agent.name"] for s in calls} == {"investigation"}
    assert {s.attributes["gen_ai.prompt.name"] for s in calls} >= {"planner", "writer", "document_answer"}


def test_a_failed_agent_is_an_error_span_and_the_others_finish(spans, monkeypatch) -> None:
    def broken(run: Any, task: Any) -> Result:
        raise RuntimeError("the store is gone")
    monkeypatch.setattr(run_task, "forecast", broken)
    docs_p = tracing.wrap(RoleFake(RagAnswer=[rag(), rag()]))
    a = ask(JUNE, investigator(planner(), docs=documents(docs_p), forecasts="store.sqlite"))
    assert a.status == "answered"
    got = spans()
    (forecast,) = [s for s in got if s.name == "invoke_agent forecast"]
    assert forecast.status.status_code is StatusCode.ERROR
    assert forecast.attributes["aref.status"] == "failed"
    assert "the store is gone" in forecast.status.description
    others = [s for s in got if s.name in ("invoke_agent sales", "invoke_agent documents")]
    assert others and all(s.status.status_code is not StatusCode.ERROR for s in others)
    (root,) = [s for s in got if s.name == ROOT]
    assert root.status.status_code is not StatusCode.ERROR        # the answer went out


def test_the_runs_first_log_line_names_its_trace(spans, capsys) -> None:
    import json
    a = ask(JUNE, investigator(planner(), docs=documents(
        tracing.wrap(RoleFake(RagAnswer=[rag(), rag()]))), store=MemoryStore()))
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]
    (started,) = [x for x in lines if x.get("event") == "investigate_started"]
    (root,) = [s for s in spans() if s.name == ROOT]
    assert started["trace"] == a.investigation["id"]
    assert started["trace_id"] == f"{root.context.trace_id:032x}"
