"""What can go wrong around a report's gate and its list (design audit, 23 Dec 2026).

* a publish that fails once can be finished by sending the same decision again, and the first
  person who decided stays the one on the record;
* two approvers at the same moment: one decides, the other is told so;
* the newest run is always on the list, however many runs exist;
* a run whose worker died does not stay "running", and a failed run is counted for the alarm.

Offline: DynamoDB and S3 are ``moto``.
"""

from __future__ import annotations

import json

import pytest

pytest.importorskip("langgraph")
pytest.importorskip("moto")

import test_web_api as t  # noqa: E402
from test_web_api import ASHA_SUB, BEA, BEA_SUB, RAVI, aws, call, chat_app, run_to_gate, web  # noqa: E402, F401

from agentic_reporting.agents.report import report_rows  # noqa: E402
from agentic_reporting.api import web_api  # noqa: E402
from agentic_reporting.core import audit  # noqa: E402
from agentic_reporting.core.providers.fake import FactsFakeProvider  # noqa: E402
from agentic_reporting.core.store.base import ORG  # noqa: E402


class FailsOnce:
    """The blob store, but the first write of a published report fails (S3 answers 503)."""

    def __init__(self, blobs):
        self.blobs, self.failed = blobs, False

    def put(self, key, data, content_type):
        if key.startswith("reports/") and not self.failed:
            self.failed = True
            raise RuntimeError("S3 503 SlowDown")
        return self.blobs.put(key, data, content_type)

    def get(self, key):
        return self.blobs.get(key)


def decide(web, app, thread, decision, who=t.ASHA):  # noqa: F811
    return call(web, app, "POST", f"/api/reports/{thread}/decision", {"decision": decision}, who=who)


def test_a_publish_that_failed_once_is_finished_by_the_same_decision(web, chat_app, sales_db):  # noqa: F811
    web.blobs = FailsOnce(web.blobs)
    thread = run_to_gate(web, chat_app, sales_db, who=RAVI)
    code, body = decide(web, chat_app, thread, "approve")
    assert code == 502 and body["error"] == "not_finished" and "again" in body["message"]
    assert audit.find(web.store, thread) is None
    code, body = decide(web, chat_app, thread, "reject", who=BEA)
    assert code == 409 and "already approved" in body["message"]        # the first answer stands
    code, row = decide(web, chat_app, thread, "approve", who=BEA)
    assert code == 200 and row["status"] == "approved"
    row = audit.find(web.store, thread)
    assert row["decision"] == "approved" and row["decided_by"] == ASHA_SUB
    code, shown = call(web, chat_app, "GET", f"/api/reports/{thread}")
    assert shown["status"] == "approved" and shown["html"] and shown["decided_by"] == ASHA_SUB


def test_only_an_approver_may_finish_a_failed_publish(web, chat_app, sales_db):  # noqa: F811
    web.blobs = FailsOnce(web.blobs)
    thread = run_to_gate(web, chat_app, sales_db)
    decide(web, chat_app, thread, "approve")
    assert decide(web, chat_app, thread, "approve", who=RAVI)[0] == 403


def test_two_approvers_at_the_same_moment(web, chat_app, sales_db):  # noqa: F811
    thread = run_to_gate(web, chat_app, sales_db, who=RAVI)
    assert report_rows.claim(web.store, thread, BEA_SUB, web.clock())    # bea's request is running
    code, body = decide(web, chat_app, thread, "reject")
    assert code == 409 and body["error"] == "busy"
    report_rows.release(web.store, thread)
    assert decide(web, chat_app, thread, "reject")[0] == 200
    assert report_rows.claim(web.store, thread, BEA_SUB, web.clock())    # a decision frees its claim


def test_the_newest_run_is_listed_however_many_there_are(web, chat_app):  # noqa: F811
    for i in range(205):                       # rows written before the time index existed
        web.store.put(ORG, web_api.RUN_KIND, f"tiny-reporu-{i:04d}",
                      {"thread": f"tiny-reporu-{i:04d}", "status": "failed",
                       "started_at": f"2026-12-01T00:{i // 60:02d}:{i % 60:02d}+00:00"})
    code, row = call(web, chat_app, "POST", "/api/reports/run", {"skill": "tiny-report"})
    listed = call(web, chat_app, "GET", "/api/reports")[1]["reports"]
    assert code == 202 and len(listed) == 50
    assert listed[0]["thread"] == row["thread"]


@pytest.mark.parametrize("status,minutes,want", [
    ("running", 19, "running"), ("running", 21, "failed"),
    ("queued", 60, "queued"), ("queued", 70, "failed"), ("paused", 9000, "paused"),
    ("paused", 91 * 1440, "failed"),
])
def test_a_run_nobody_works_on_is_shown_as_failed(web, chat_app, status, minutes, want):  # noqa: F811
    now = web.clock()
    row = {"thread": "tiny-report-x", "skill": "tiny-report", "started_by": ASHA_SUB, "status": status}
    report_rows.create(web.store, {**row, "started_at": report_rows.iso(now - minutes * 60)})
    shown = call(web, chat_app, "GET", "/api/reports/tiny-report-x")[1]
    assert shown["status"] == want
    assert call(web, chat_app, "GET", "/api/reports")[1]["reports"][0]["status"] == want
    assert web.store.get(ORG, web_api.RUN_KIND, "tiny-report-x")["status"] == status   # only shown


def test_a_failed_run_is_counted_for_the_alarm(web, chat_app, sales_db, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setenv("AR_METRICS_NAMESPACE", "Aref")
    monkeypatch.setenv("AR_ENV", "aref-test")
    row = call(web, chat_app, "POST", "/api/reports/run", {"skill": "tiny-report"})[1]
    monkeypatch.setattr("agentic_reporting.agents.report.graph.write_preview", lambda *a: 1 / 0)
    done = web_api.run_report(row["thread"], web, db=sales_db, provider=FactsFakeProvider())
    assert done["status"] == "failed" and "ZeroDivisionError" in done["error"]
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if "ReportFailures" in line]
    assert len(lines) == 1 and lines[0]["ReportFailures"] == 1 and lines[0]["Environment"] == "aref-test"
