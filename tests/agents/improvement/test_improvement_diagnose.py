"""Steps 1 to 3 on AWS: collect, group, diagnose; and the two steps of the Lambda."""

from __future__ import annotations

import json
import threading
import time
from datetime import UTC, date, datetime
from typing import Any

import pytest
from improvement_helpers import WRITER, a_failure, says

from agentic_reporting.agents.improvement import handler
from agentic_reporting.agents.improvement.collect import collect, trace_of
from agentic_reporting.agents.improvement.diagnose import (
    AT_ONCE,
    Evidence,
    FileChoice,
    Finding,
    Stamp,
    copies,
    diagnose,
)
from agentic_reporting.agents.improvement.files import Desk
from agentic_reporting.agents.improvement.group import GroupTitle, group, name_group
from agentic_reporting.agents.improvement.records import Diagnosis
from agentic_reporting.core import ops
from agentic_reporting.core.blobs import LocalBlobs
from agentic_reporting.core.providers import LLMResponse
from agentic_reporting.core.store.memory import MemoryStore

TODAY = date(2026, 12, 29)
STAMP = Stamp(datetime(2026, 12, 29, tzinfo=UTC), "release-abc1234")
FOUND = Finding(fault="rule_wrong", file=WRITER, description="The second rule asks for a cause.")
CHOICE = FileChoice(files=[WRITER])


def write_day(blobs: LocalBlobs, day: str, *lines: str) -> None:
    blobs.put(f"feedback/{day}.jsonl", "\n".join(lines).encode("utf-8"), "application/x-ndjson")


def store_with_trace(trace_id: str = "trace-1") -> MemoryStore:
    store = MemoryStore()
    span = {"name": "chat gemma", "kind": "model", "ms": 900, "error": "ThrottlingException"}
    ops.record(store, {"route": "investigate", "status": "answered",
                       "trace": {"trace_id": trace_id, "spans": [span]}}, seconds=1.0)
    return store


# --- collect ------------------------------------------------------------------------------------

def test_the_failures_of_the_last_seven_days_are_collected(tmp_path: Any) -> None:
    blobs = LocalBlobs(tmp_path)
    write_day(blobs, "2026-12-29", a_failure().to_json_line(), "", "{broken")
    write_day(blobs, "2026-12-23", a_failure(id="f-2").to_json_line())
    write_day(blobs, "2026-12-22", a_failure(id="f-3").to_json_line())
    found = collect(blobs, TODAY)
    assert [one.id for one in found.failures] == ["f-1", "f-2"]
    assert found.unreadable == 2


@pytest.mark.parametrize("changes", [
    {"signal": "approve", "reason": None}, {"signal": "thumb_up", "reason": None},
    {"signal": "refused", "reason": "unsafe_text"}, {"signal": "outcome", "reason": "cause_confirmed"},
    {"signal": "dismiss", "reason": "not_a_real_change", "agent": None, "prompt": None}])
def test_a_good_signal_is_no_failure(tmp_path: Any, changes: dict[str, Any]) -> None:
    write_day(LocalBlobs(tmp_path), "2026-12-29", a_failure(**changes).to_json_line())
    assert collect(LocalBlobs(tmp_path), TODAY).failures == []


def test_a_trace_is_found_by_its_id() -> None:
    store = store_with_trace("trace-9")
    assert trace_of(store, "trace-9")["spans"][0]["error"] == "ThrottlingException"
    assert trace_of(store, "trace-1") is None


# --- group --------------------------------------------------------------------------------------

def test_failures_group_by_agent_signal_reason_and_prompt_hash() -> None:
    other_hash = {"name": "writer", "hash": "0" * 12}
    failures = [a_failure(), a_failure(id="f-2", trace_id="trace-2"), a_failure(id="f-3", reason="too_long"),
                a_failure(id="f-4", prompt=other_hash)]
    groups = group(failures)
    assert [one.count for one in groups] == [2, 1, 1]
    assert groups[0].trace_ids == ("trace-1", "trace-2")
    assert groups[0].name == "investigation check failed cause word"


@pytest.mark.parametrize("signal", ["reject", "edit"])
def test_a_ticket_that_says_something_untrue_is_a_failure_of_its_own_kind(tmp_path: Any, signal: str) -> None:
    ticket = {"signal": signal, "agent": "action", "by": "u:asha",
              "prompt": {"name": "ticket", "hash": "0" * 12}}
    write_day(LocalBlobs(tmp_path), "2026-12-29",
              a_failure(**ticket, reason="wrong_fact").to_json_line(),
              a_failure(**ticket, id="f-2", reason="wording").to_json_line())
    groups = group(collect(LocalBlobs(tmp_path), TODAY).failures)
    assert {one.name for one in groups} == {f"action {signal} wrong fact", f"action {signal} wording"}


def test_a_model_names_the_group_and_code_takes_over_when_the_name_is_bad() -> None:
    first = group([a_failure()])[0]
    assert name_group(says(GroupTitle(name="summary states a cause")), first).name == "summary states a cause"
    bad = [GroupTitle(name='the "cause" rule'), GroupTitle(name="a name with far too many words in it here")]
    assert name_group(says(*bad), first) == first


# --- diagnose -----------------------------------------------------------------------------------

def test_a_diagnosis_names_the_file_and_its_hash() -> None:
    model = says(CHOICE, FOUND)
    found = diagnose(group([a_failure()]), Evidence(Desk(), store_with_trace()), model, STAMP)
    assert len(found) == 1 and found[0].fault == "rule_wrong"
    assert (found[0].file, found[0].file_hash) == (WRITER, Desk().hash(WRITER))
    asked = model.calls[1]["messages"][0]["content"]
    assert "ThrottlingException" in asked and f"FILE {WRITER}" in asked


def test_a_quotation_or_a_file_it_did_not_read_is_asked_again() -> None:
    quoted = FOUND.model_copy(update={"description": 'It says "state a cause".'})
    elsewhere = FOUND.model_copy(update={"file": "specs/investigate.yaml"})
    model = says(CHOICE, quoted, elsewhere, FOUND)
    assert len(diagnose(group([a_failure()]), Evidence(Desk(), MemoryStore()), model, STAMP)) == 1
    assert "REPAIR" in model.calls[3]["messages"][0]["content"]


def test_no_good_answer_means_no_diagnosis() -> None:
    quoted = FOUND.model_copy(update={"description": 'It says "state a cause".'})
    model = says(CHOICE, quoted, quoted, quoted)
    assert diagnose(group([a_failure()]), Evidence(Desk(), MemoryStore()), model, STAMP) == []


def test_words_copied_from_a_trace_are_noticed() -> None:
    trace = "the person typed why did my bonus fall in the month of may"
    assert copies("It failed on why did my bonus fall in general.", trace)
    assert not copies("It failed because a rule is missing.", trace)


class Slow:
    """A model that counts how many calls run at the same time."""

    name, model = "fake", "slow"

    def __init__(self) -> None:
        self.running, self.most, self.lock = 0, 0, threading.Lock()

    def complete(self, *, schema: Any, **_: Any) -> LLMResponse:
        with self.lock:
            self.running += 1
            self.most = max(self.most, self.running)
        time.sleep(0.02)
        with self.lock:
            self.running -= 1
        reply = CHOICE if schema is FileChoice else FOUND
        return LLMResponse(text="", parsed=reply, provider="fake", model="slow", input_tokens=0,
                           output_tokens=0, cost_usd=0.0, structured_mode="native")


def test_one_agent_for_each_group_and_at_most_five_at_once() -> None:
    model = Slow()
    groups = group([a_failure(id=f"f-{n}", prompt={"name": "writer", "hash": f"{n:012x}"}) for n in range(9)])
    found = diagnose(groups, Evidence(Desk(), MemoryStore()), model, STAMP)
    assert [one.group.id for one in found] == [one.id for one in groups]
    assert 1 < model.most <= AT_ONCE


# --- the Lambda ---------------------------------------------------------------------------------

def test_the_two_steps_leave_typed_diagnoses_and_nothing_else(tmp_path: Any) -> None:
    blobs = LocalBlobs(tmp_path)
    write_day(blobs, "2026-12-29", a_failure().to_json_line())
    assert handler.collect_step("run-1", blobs, TODAY)["go"] == "diagnose"
    for _ in range(2):              # a second try of the step writes over the first
        model = says(GroupTitle(name="summary states a cause"), CHOICE, FOUND)
        assert handler.diagnose_step("run-1", blobs, store_with_trace(), model)["diagnoses"] == 1
    [key] = blobs.keys("improvement/diagnoses/")
    found = Diagnosis.model_validate_json(blobs.get(key))
    assert key == f"improvement/diagnoses/run-1/{found.group.id}.json"
    assert found.group.name == "summary states a cause"


def test_a_group_whose_agent_is_not_in_the_package_is_counted(tmp_path: Any,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    blobs = LocalBlobs(tmp_path / "store")
    write_day(blobs, "2026-12-29", a_failure().to_json_line())
    handler.collect_step("run-1", blobs, TODAY)
    monkeypatch.setattr(handler, "Desk", lambda: Desk(tmp_path))
    done = handler.diagnose_step("run-1", blobs, MemoryStore(), says(GroupTitle(name="a cause")))
    assert done == {"diagnoses": 0, "without_diagnosis": 1}


def test_a_week_without_failures_asks_no_model(tmp_path: Any) -> None:
    done = handler.collect_step("run-1", LocalBlobs(tmp_path), TODAY)
    assert (done["go"], done["groups"]) == ("stop", 0)


def test_a_used_up_day_asks_no_model(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DAILY_USD_CAP", "0")
    model = says()
    assert handler.diagnose_step("run-1", LocalBlobs(tmp_path), MemoryStore(), model)["diagnoses"] == 0
    assert model.calls == []


def test_the_log_line_of_a_step_holds_only_counts(tmp_path: Any, monkeypatch: pytest.MonkeyPatch,
                                                  capsys: pytest.CaptureFixture) -> None:
    monkeypatch.setenv("IMPROVEMENT_STORE", tmp_path.as_uri())
    out = handler.handler({"step": "collect", "run": "run-1"})
    assert out == {"run": "run-1", "go": "stop", "failures": 0, "unreadable": 0, "groups": 0}
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["event"] == "improvement_step"
