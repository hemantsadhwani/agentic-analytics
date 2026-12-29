"""The Lambda behind the steps: one trace for a whole case, one log line for each call."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("a2a")
pytest.importorskip("jwt")
pytest.importorskip("opentelemetry.sdk.trace")

from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter  # noqa: E402

from agentic_reporting.core import tracing  # noqa: E402
from agentic_reporting.workflows.tower import handler  # noqa: E402
from eval.demand_sample import sample  # noqa: E402
from eval.tower_world import TowerWorld  # noqa: E402

ASHA = "u:asha"


def test_every_step_of_a_case_runs_under_the_trace_the_case_holds(sales: Path) -> None:
    spans = InMemorySpanExporter()
    tracing.set_exporter(spans)
    world = TowerWorld(sample(sales), sales)
    world.press(ASHA, "2013-09")
    steps: dict[str, set[str]] = {}
    for span in spans.get_finished_spans():
        if span.name.startswith("control-tower"):
            steps.setdefault(f"{span.context.trace_id:032x}", set()).add(span.attributes["aref.step"])
    all_steps = {"open", "investigate", "review", "propose", "rules", "wait_for_person"}
    assert steps == {case.trace_id: all_steps for case in world.cases(ASHA)}


def test_a_step_that_fails_is_logged_by_its_kind_and_raised(monkeypatch: pytest.MonkeyPatch,
                                                            capsys: pytest.CaptureFixture[str]) -> None:
    def broken(bench: Any, event: dict[str, Any]) -> dict[str, Any]:
        raise LookupError("a private detail")
    monkeypatch.setattr(handler, "_bench", lambda: None)
    monkeypatch.setattr(handler, "work", broken)
    with pytest.raises(LookupError):
        handler.handler({"step": "rules", "case": "C-0123456789", "owner": ASHA})
    line = json.loads(capsys.readouterr().out)
    assert (line["event"], line["step"], line["error"]) == ("tower_step", "rules", "LookupError")
    assert "private" not in json.dumps(line)
