"""``infra/trace_show.py``: span lines from the log route, printed as one tree (ADR-0037)."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("opentelemetry.sdk")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "infra"))

import trace_show  # noqa: E402

from agentic_reporting.core import trace_export, tracing  # noqa: E402


@pytest.fixture
def lines():
    """Real span lines: a small trace written by the log route itself."""
    out = io.StringIO()
    tracing.set_exporter(trace_export.LineExporter(out))
    try:
        with tracing.trace("sales-assistant"):
            with (tracing.observation("planner", as_type="agent"),
                  tracing.observation("llm", as_type="generation", model="m-1") as g):
                g.update(model="m-1", usage_details={"input": 800, "output": 90},
                         cost_details={"total": 0.00042}, metadata={"schema": "Plan"})
            with (tracing.observation("sales", as_type="agent", metadata={"task": "t1"}),
                  tracing.observation("governed_sql", as_type="tool")):
                pass
            with pytest.raises(RuntimeError), tracing.observation("forecast", as_type="agent"):
                raise RuntimeError("the store is gone")
        with tracing.trace("sales-assistant"):          # a second, unrelated trace
            pass
    finally:
        tracing.reset()
    return ["START RequestId: 1", "not json {", *out.getvalue().splitlines(),
            json.dumps({"event": "ask", "trace_id": "x"})]


def test_only_span_lines_of_the_named_trace_are_kept(lines) -> None:
    every = trace_show.spans_of(lines)
    ids = [s["trace_id"] for s in every]
    assert len(every) == 7 and len(set(ids)) == 2
    first = ids[0]
    assert {s["trace_id"] for s in trace_show.spans_of(lines, first)} == {first}
    assert len(trace_show.spans_of(lines, first)) == 6


def test_the_tree_nests_children_and_totals_the_model_calls(lines) -> None:
    spans = trace_show.spans_of(lines)
    text = trace_show.tree(trace_show.spans_of(lines, spans[0]["trace_id"]))
    rows = text.splitlines()
    assert rows[0].startswith("invoke_agent sales-assistant")
    assert rows[1].startswith("  invoke_agent planner")
    assert rows[2].startswith("    chat m-1") and "800 in / 90 out" in rows[2]
    assert "$0.000420" in rows[2] and "schema=Plan" in rows[2] and "client" in rows[2]
    assert rows[3].startswith("  invoke_agent sales") and "task=t1" in rows[3]
    assert rows[4].startswith("    execute_tool governed_sql")
    assert rows[5].startswith("  invoke_agent forecast") and "ERROR: RuntimeError: the store" in rows[5]
    assert rows[-2].startswith("6 spans, 1 function(s)")
    assert rows[-1] == "1 model calls, 800 tokens in, 90 out, $0.000420, 1 span(s) in error"


def test_a_span_whose_parent_is_missing_is_shown_as_a_root(lines) -> None:
    spans = trace_show.spans_of(lines)
    mine = [s for s in spans if s["trace_id"] == spans[0]["trace_id"]
            and not s["name"].endswith("sales-assistant")]
    text = trace_show.tree(mine)                       # the root's line was lost
    assert text.splitlines()[0].startswith("invoke_agent planner")
    assert trace_show.tree([]) == "no spans"


def test_reading_a_file(lines, tmp_path, capsys) -> None:
    f = tmp_path / "spans.jsonl"
    f.write_text("\n".join(lines), encoding="utf-8")
    assert trace_show.main(["--file", str(f)]) == 2           # two traces: name one
    assert "several traces" in capsys.readouterr().err
    trace = trace_show.spans_of(lines)[0]["trace_id"]
    assert trace_show.main(["--file", str(f), trace]) == 0
    assert "invoke_agent sales-assistant" in capsys.readouterr().out


@pytest.mark.parametrize("argv", [["aref-dev"], ["aref-dev", "nothex"], ["prod", "a" * 32]])
def test_a_bad_target_or_trace_id_is_refused_before_any_aws_call(argv) -> None:
    with pytest.raises(SystemExit) as e:
        trace_show.main(argv)
    assert e.value.code == 2


def test_the_newest_answers_trace_is_read_from_its_metrics_line() -> None:
    good = "ab" * 16
    rows = ["not json", json.dumps({"event": "answer_metrics", "trace_id": None}),
            json.dumps({"event": "answer_metrics", "trace_id": "short"}),
            json.dumps({"event": "answer_metrics", "trace_id": good}),
            json.dumps({"event": "answer_metrics", "trace_id": "cd" * 16})]
    assert trace_show.last_trace(rows) == good
    assert trace_show.last_trace([]) is None


class _Logs:
    """A stand-in for the CloudWatch Logs client: two queries, each complete at once."""

    def __init__(self, answers: list[list[str]]) -> None:
        self.answers, self.queries = answers, []

    def get_paginator(self, name: str):
        class P:
            def paginate(self, **kw):
                return [{"logGroups": [{"logGroupName": "/aws/lambda/aref-dev-agui"},
                                       {"logGroupName": "/aws/lambda/aref-dev-demand-worker"},
                                       {"logGroupName": "/aws/lambda/aref-dev-pipeline"}]}]
        return P()

    def start_query(self, **kw):
        self.queries.append(kw)
        return {"queryId": str(len(self.queries) - 1)}

    def get_query_results(self, **request: str):
        rows = self.answers[int(request["queryId"])]           # boto3's camelCase keyword
        return {"status": "Complete",
                "results": [[{"field": "@message", "value": m}, {"field": "@ptr", "value": "p"}]
                            for m in rows]}


def test_last_asks_for_the_newest_answer_then_for_its_spans(lines, monkeypatch, capsys) -> None:
    boto3 = pytest.importorskip("boto3")
    spans = trace_show.spans_of(lines)
    trace = spans[0]["trace_id"]
    logs = _Logs([[json.dumps({"event": "answer_metrics", "trace_id": trace})],
                  [json.dumps(s) for s in spans]])
    monkeypatch.setattr(boto3, "client", lambda *a, **k: logs)
    assert trace_show.main(["aref-dev", "last"]) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"trace {trace}") and "invoke_agent planner" in out
    first, second = logs.queries
    # only the groups of functions that answer people, never the pipeline's
    assert first["logGroupNames"] == ["/aws/lambda/aref-dev-agui", "/aws/lambda/aref-dev-demand-worker"]
    assert "answer_metrics" in first["queryString"] and trace in second["queryString"]
