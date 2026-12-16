"""The answer metrics line (agentic_reporting/metrics.py, ADR-0037): CloudWatch's Embedded
Metric Format, one line per answer, off unless the namespace is set."""

from __future__ import annotations

import json

import pytest

from agentic_reporting import metrics


def lines(capsys) -> list[dict]:
    return [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]


def test_off_without_a_namespace(monkeypatch, capsys) -> None:
    monkeypatch.delenv("AR_METRICS_NAMESPACE", raising=False)
    with metrics.answering() as m:
        m.update(route="sql", status="answered", cost_usd=0.001)
    assert lines(capsys) == []


def test_one_answer_is_one_line_in_the_embedded_metric_format(monkeypatch, capsys) -> None:
    monkeypatch.setenv("AR_METRICS_NAMESPACE", "Aref")
    monkeypatch.setenv("AR_ENV", "aref-test")
    with metrics.answering() as m:
        m.update(route="investigate", status="answered", cost_usd=0.0085123456)
    (rec,) = lines(capsys)
    (directive,) = rec["_aws"]["CloudWatchMetrics"]
    assert directive["Namespace"] == "Aref" and directive["Dimensions"] == [["Environment"]]
    assert directive["Metrics"] == [
        {"Name": "Answers", "Unit": "Count"}, {"Name": "AnswerErrors", "Unit": "Count"},
        {"Name": "AnswerSeconds", "Unit": "Seconds"}, {"Name": "AnswerCostUsd", "Unit": "None"}]
    assert isinstance(rec["_aws"]["Timestamp"], int) and rec["_aws"]["Timestamp"] > 1.7e12
    # every metric named in the directive is a number on the line; the dimension is text
    for m_ in directive["Metrics"]:
        assert isinstance(rec[m_["Name"]], (int, float)) and not isinstance(rec[m_["Name"]], bool)
    assert rec["Environment"] == "aref-test"
    assert (rec["Answers"], rec["AnswerErrors"], rec["AnswerCostUsd"]) == (1, 0, 0.0085123)
    assert 0 <= rec["AnswerSeconds"] < 5
    # the route and status are plain fields (a log query groups by them), never dimensions
    assert (rec["route"], rec["status"], rec["event"]) == ("investigate", "answered", "answer_metrics")
    assert "route" not in sum(directive["Dimensions"], [])


def test_a_raise_counts_as_an_error_and_is_reraised(monkeypatch, capsys) -> None:
    monkeypatch.setenv("AR_METRICS_NAMESPACE", "Aref")
    with pytest.raises(ValueError, match="boom"):
        with metrics.answering():
            raise ValueError("boom")
    (rec,) = lines(capsys)
    assert (rec["Answers"], rec["AnswerErrors"], rec["status"]) == (1, 1, None)


def test_a_refusal_is_not_an_error(monkeypatch, capsys) -> None:
    monkeypatch.setenv("AR_METRICS_NAMESPACE", "Aref")
    with metrics.answering() as m:
        m.update(route=None, status="not_understood")
    (rec,) = lines(capsys)
    assert rec["AnswerErrors"] == 0 and rec["status"] == "not_understood"


def test_the_public_ask_writes_its_metrics_line(monkeypatch, capsys, tmp_path) -> None:
    """Through the real demo API on the fake model: the line carries the answer's own route."""
    from pathlib import Path
    db = Path(__file__).resolve().parent.parent / "samples" / "adventureworks.sqlite"
    if not db.is_file():
        pytest.skip("needs samples/adventureworks.sqlite")
    monkeypatch.setenv("AR_METRICS_NAMESPACE", "Aref")
    monkeypatch.setenv("AR_ENV", "aref-test")
    from agentic_reporting.demo_api import Demo, MemoryBudget
    demo = Demo(db, "fake", "fake", MemoryBudget(10, 1.0), workdir=tmp_path / "work")
    code, body = demo.ask({"question": "Sales by month, 2013"})
    assert code == 200
    recs = [x for x in lines(capsys) if x.get("event") == "answer_metrics"]
    (rec,) = recs
    assert rec["status"] == body["status"] and rec["route"] == body.get("route")
    assert rec["Answers"] == 1 and rec["AnswerErrors"] == 0


def test_the_line_names_the_trace_of_its_answer_and_never_an_older_one(monkeypatch, capsys) -> None:
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from agentic_reporting import tracing
    monkeypatch.setenv("AR_METRICS_NAMESPACE", "Aref")
    exporter = InMemorySpanExporter()
    tracing.set_exporter(exporter)
    try:
        with metrics.answering():
            with tracing.trace("sales-assistant"):
                pass                                   # the root has ended when the line is written
        with metrics.answering():
            pass                                       # no trace this time: no stale id
    finally:
        tracing.reset()
    first, second = lines(capsys)
    (span,) = exporter.get_finished_spans()
    assert first["trace_id"] == f"{span.context.trace_id:032x}"
    assert second["trace_id"] is None
