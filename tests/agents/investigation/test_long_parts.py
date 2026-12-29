"""The parts of a long investigation on their own (ADR-0049): the ledger, the books on DynamoDB,
the sign-in service, Step Functions, the data a job keeps, the limits, the interpreter."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from investigate_helpers import AW, gate_for
from long_helpers import DEFINITION, FALL, NOW, MemoryBlobs, spec

from agentic_reporting.agents.investigation.investigator import Investigator
from agentic_reporting.agents.investigation.long import codec, data, rules
from agentic_reporting.agents.investigation.long.access import CognitoDirectory, Person
from agentic_reporting.agents.investigation.long.ledger import Done, Ledger
from agentic_reporting.agents.investigation.long.records import CHOSEN, SAVED, Job, Records, iso, new_id, rank
from agentic_reporting.agents.sales_chat.forecast_chat import Forecasts
from agentic_reporting.core.day_budget import DynamoBudget, MemoryBudget
from agentic_reporting.core.step_functions import StepFunctions
from agentic_reporting.core.store.memory import MemoryStore
from eval import state_machine as sm

needs_aw = pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite")


def a_job(**changes: Any) -> Job:
    gate = gate_for(FALL)
    return Job(**{**dict(id="long-1", owner="u:asha", user_id="asha", username="asha-login", question=FALL,
                         scope=gate.scope, periods=gate.periods, readers=["all"], usd=0.05, model_calls=60,
                         asked_at=iso(NOW)), **changes})


# --- the ledger ------------------------------------------------------------------------------------

@needs_aw
def test_a_step_is_done_once_and_counted_once() -> None:
    store, budget, made = MemoryStore(lambda: NOW), MemoryBudget(10, 1.0), []
    ledger = Ledger(store, MemoryBlobs(), budget, clock=lambda: NOW)

    def work() -> Done:
        made.append(1)
        return Done({"n": len(made)}, usd=0.01, calls=1)

    assert [ledger.once(a_job(), "choose.1", work).out["n"] for _ in range(3)] == [1, 1, 1]
    day = iso(NOW)[:10]
    assert store.get("u:asha", "budget", day)["usd"] == 0.01 and budget.days[day]["spent_usd"] == 0.01


@needs_aw
def test_the_first_of_two_workers_counts() -> None:
    ledger = Ledger(MemoryStore(lambda: NOW), MemoryBlobs(), MemoryBudget(10, 1.0), clock=lambda: NOW)

    def slow() -> Done:                              # while it works, another worker finishes the step
        ledger.once(a_job(), "test.1.t1", lambda: Done({"by": "fast"}, usd=0.01))
        return Done({"by": "slow"}, usd=0.02)

    assert ledger.once(a_job(), "test.1.t1", slow).out == {"by": "fast"}
    assert ledger.budget.days[iso(NOW)[:10]]["spent_usd"] == 0.01


@needs_aw
def test_a_large_result_is_a_file_and_reads_back_the_same() -> None:
    blobs = MemoryBlobs()
    ledger = Ledger(MemoryStore(lambda: NOW), blobs, clock=lambda: NOW, inline_bytes=100)
    out = {"rows": list(range(500))}
    assert ledger.once(a_job(), "check.1", lambda: Done(out)).out == out
    assert ledger.read(a_job(), "check.1").out == out
    assert [name.startswith("long/long-1/check.1-") for name in blobs.files] == [True]
    blobs.files.clear()
    with pytest.raises(RuntimeError, match="gone"):
        ledger.read(a_job(), "check.1")


def test_the_shared_books_on_dynamodb_count_a_step_once(monkeypatch: Any) -> None:
    for name, value in (("AWS_DEFAULT_REGION", "ap-south-1"), ("AWS_ACCESS_KEY_ID", "test"),
                        ("AWS_SECRET_ACCESS_KEY", "test")):
        monkeypatch.setenv(name, value)
    boto3, moto = pytest.importorskip("boto3"), pytest.importorskip("moto")
    with moto.mock_aws():
        client = boto3.client("dynamodb", region_name="ap-south-1")
        client.create_table(TableName="budget", BillingMode="PAY_PER_REQUEST",
                            KeySchema=[{"AttributeName": "day", "KeyType": "HASH"}],
                            AttributeDefinitions=[{"AttributeName": "day", "AttributeType": "S"}])
        budget = DynamoBudget("budget", 10, 1.0)
        said = [budget.spend_once("long-1.choose.1", 0.01, "2026-12-28") for _ in range(3)]
        assert said == [True, False, False] and budget.spend_once("long-1.choose.2", 0.01, "2026-12-28")
        item = client.get_item(TableName="budget", Key={"day": {"S": budget.key_prefix + "2026-12-28"}})
        assert float(item["Item"]["spent_usd"]["N"]) == pytest.approx(0.02)


# --- records ---------------------------------------------------------------------------------------

@needs_aw
def test_a_job_reads_back_as_it_was_asked() -> None:
    records = Records(MemoryStore(lambda: NOW), rules.load(), lambda: NOW)
    records.create(a_job())
    assert records.job("u:asha", "long-1") == a_job()
    assert records.job("u:ben", "long-1") is None and records.job("u:asha", "bad#id") is None


@needs_aw
def test_a_late_step_moves_nothing_back() -> None:
    records, job = Records(MemoryStore(lambda: NOW), rules.load(), lambda: NOW), a_job()
    records.advance(job, rank(3, CHOSEN), status="running", round=3)
    records.advance(job, rank(2, SAVED), status="running", round=2)
    assert records.progress(job)["round"] == 3
    records.end(job, "cancelled")
    records.advance(job, rank(4, CHOSEN), status="running")
    records.end(job, "done")
    assert records.progress(job)["status"] == "cancelled"


@needs_aw
def test_only_its_own_lock_is_freed() -> None:
    records = Records(MemoryStore(lambda: NOW), rules.load(), lambda: NOW)
    old, new = a_job(), a_job(id="long-2")
    assert records.lock(old) and not records.lock(new)
    records.unlock(old)
    assert records.lock(new)
    records.unlock(old)                                  # late
    assert records.locked_by("u:asha") == "long-2"


def test_an_id_is_a_legal_execution_name_and_sorts_by_time() -> None:
    first, second = new_id(NOW), new_id(NOW + 1)
    assert first < second and len(first) <= 80 and first.replace("-", "").isalnum()


# --- the sign-in service ---------------------------------------------------------------------------

class Pool:
    """``cognito-idp`` with one person in it, as boto3 answers."""

    class exceptions:  # noqa: N801  (boto3's own name)
        class UserNotFoundException(Exception):  # noqa: N818
            pass

    def __init__(self, sub: str = "s-1", enabled: bool = True, groups: Any = ("a", "b", "c")) -> None:
        self.sub, self.enabled, self.names, self.asked = sub, enabled, groups, 0

    def admin_get_user(self, *, UserPoolId: str, Username: str) -> dict[str, Any]:  # noqa: N803
        self.asked += 1
        if Username != "asha":
            raise self.exceptions.UserNotFoundException
        return {"Enabled": self.enabled, "UserAttributes": [{"Name": "sub", "Value": self.sub}]}

    def admin_list_groups_for_user(self, *, NextToken: str = "0", **_: Any) -> dict[str, Any]:  # noqa: N803
        at = int(NextToken)
        more = {"NextToken": str(at + 2)} if at + 2 < len(self.names) else {}
        return {"Groups": [{"GroupName": name} for name in self.names[at:at + 2]], **more}


def test_groups_come_from_the_sign_in_service_each_time() -> None:
    pool = Pool()
    directory, asha = CognitoDirectory("pool", pool), Person("s-1", "asha")
    assert directory.groups(asha) == {"a", "b", "c"}
    pool.names = ()
    assert directory.groups(asha) == frozenset() and pool.asked == 2


@pytest.mark.parametrize(("pool", "person"), [
    (Pool(enabled=False), Person("s-1", "asha")), (Pool(sub="s-2"), Person("s-1", "asha")),
    (Pool(), Person("s-1", "gone"))])
def test_switched_off_replaced_or_deleted_is_nobody(pool: Pool, person: Person) -> None:
    assert CognitoDirectory("pool", pool).groups(person) is None


def test_a_sign_in_service_that_does_not_answer_is_an_error_not_a_yes() -> None:
    pool = Pool()
    pool.admin_list_groups_for_user = lambda **_: 1 / 0
    with pytest.raises(ZeroDivisionError):
        CognitoDirectory("pool", pool).groups(Person("s-1", "asha"))


# --- Step Functions --------------------------------------------------------------------------------

@needs_aw
def test_a_second_start_does_nothing() -> None:
    machine = sm.StateMachine(spec(), lambda payload: {})
    client = StepFunctions("arn:machine", machine)
    ids = {"job": "long-1", "owner": "u:asha"}
    client.start("long-1", ids)
    client.start("long-1", ids)
    assert json.loads(machine.executions["long-1"].input) == ids
    machine.executions["long-1"].status = "SUCCEEDED"
    client.start("long-1", ids)                                    # it ran and ended: nothing starts
    assert list(machine.executions) == ["long-1"]


def test_the_definition_refuses_what_the_interpreter_does_not_know() -> None:
    assert sm.StateMachine(spec(), lambda payload: {})
    strange = spec()
    strange["States"]["Start"]["HeartbeatSeconds"] = 5
    with pytest.raises(ValueError, match="HeartbeatSeconds"):
        sm.StateMachine(strange, lambda payload: {})
    lost = spec()
    lost["States"]["Start"]["Next"] = "Nowhere"
    with pytest.raises(ValueError, match="Nowhere"):
        sm.StateMachine(lost, lambda payload: {})
    with pytest.raises(ValueError, match="places"):
        sm.definition(DEFINITION, function_arn="x")


def _put_at(spec_: dict[str, Any], path: str, value: Any) -> dict[str, Any]:
    *way, last = path.split("/")
    place: Any = spec_
    for name in way:
        place = place[int(name) if name.isdigit() else name]
    place[last] = value
    return spec_


@pytest.mark.parametrize(("path", "value", "says"), [
    ("Version", "1.0", "Version"),
    ("QueryLanguage", "JSONata", "QueryLanguage"),
    ("TimeoutSeconds", 0, "TimeoutSeconds"),
    ("StartAt", "Nowhere", "Nowhere"),
    ("States/Start/Retry/0/Interval", 5, "Interval"),
    ("States/Start/Retry/0/IntervalSeconds", 0, "IntervalSeconds"),
    ("States/Start/Retry/0/IntervalSeconds", 0.5, "IntervalSeconds"),
    ("States/Start/Retry/0/MaxDelaySeconds", 5, "MaxDelaySeconds"),
    ("States/Start/Retry/0/BackoffRate", 0.5, "BackoffRate"),
    ("States/Start/Retry/0/JitterStrategy", "SOME", "JitterStrategy"),
    ("States/Start/Retry/0/ErrorEquals", ["States.ALL"], "alone and last"),
    ("States/Start/Catch/0/Assign", {}, "Assign"),
    ("States/Start/Parameters/Qualifier", "live", "Qualifier"),
    ("States/Start/Parameters/Payload/id.$", "States.UUID()", "UUID"),
    ("States/Start/InputPath", "$.a", "InputPath"),
    ("States/Started/Choices/0/IsPresent", True, "choice"),
    ("States/Started/Type", "Parallel", "Parallel"),
    ("States/Test/ItemProcessor/ItemBatcher", {}, "ItemBatcher"),
    ("States/Test/ItemProcessor/ProcessorConfig", {"Mode": "DISTRIBUTED"}, "inline"),
    ("States/Test/ItemProcessor/States/TestOne/ResultSelector", {}, "ResultSelector"),
])
def test_a_field_it_does_not_do_is_refused_at_every_level(path: str, value: Any, says: str) -> None:
    with pytest.raises(ValueError, match=says):
        sm.StateMachine(_put_at(spec(), path, value), lambda payload: {})


@pytest.mark.parametrize(("raises", "seconds"), [(sm.Died, 2 + 4 + 8 + 16), (sm.TookTooLong, 2 + 4 + 8 + 16),
                                                 (ConnectionError, 5 + 10 + 20 + 40 + 6 * 60)])
def test_a_worker_that_never_comes_back_uses_every_retry_and_then_the_catch(
        raises: Any, seconds: int) -> None:
    calls: list[str] = []

    def invoke(payload: dict[str, Any]) -> dict[str, Any]:
        calls.append(payload["step"])
        if payload["step"] == "start":
            raise raises
        return {"go": "stop"}

    machine = sm.StateMachine(spec(), invoke)
    machine.start_execution(stateMachineArn="arn", name="job-1", input='{"job": "job-1", "owner": "u:asha"}')
    ended = machine.run("job-1")
    assert (ended.status, ended.path[-2:]) == ("FAILED", ["Fail", "Failed"])
    assert calls == ["start"] * (5 if seconds == 30 else 11) + ["fail"] and ended.pause_seconds == seconds


def test_every_state_can_be_reached_and_every_task_can_fail() -> None:
    all_states = spec()["States"]
    leads = {"Start"}
    for state in all_states.values():
        rules_ = [*state.get("Choices", []), *state.get("Catch", [])]
        leads |= {state.get("Next"), state.get("Default"), *(rule["Next"] for rule in rules_)}
    assert leads - {None} == set(all_states)
    for name, state in all_states.items():
        if state["Type"] in ("Task", "Map"):
            assert state["Catch"][-1]["ErrorEquals"] == ["States.ALL"], name


# --- the data a job keeps, the limits, the shapes --------------------------------------------------

def sources(tmp_path: Any, sales: bytes, forecasts: bytes | None) -> Investigator:
    warehouse, store = tmp_path / "adventureworks.sqlite", tmp_path / "f.sqlite"
    warehouse.write_bytes(sales)
    if forecasts is not None:
        store.write_bytes(forecasts)
    return Investigator(warehouse, None, forecasts=Forecasts(str(store), "picker") if forecasts else None)


def test_a_job_reads_the_files_it_began_with_whatever_goes_live(tmp_path: Any) -> None:
    blobs = MemoryBlobs()
    shelf = data.Shelf(blobs, tmp_path / "worker-1")
    version = shelf.keep("long-1", sources(tmp_path, b"old sales", b"old forecasts"))
    live = sources(tmp_path, b"NEW sales", b"NEW forecasts")          # both files are replaced in place
    for worker in ("worker-1", "worker-2"):                           # a fresh worker has no copy yet
        mine = data.Shelf(blobs, tmp_path / worker).open("long-1", version, live)
        assert mine.db.read_bytes() == b"old sales" and mine.db.name == "adventureworks.sqlite"
        assert Path(mine.forecasts.store).read_bytes() == b"old forecasts"
        assert mine.forecasts.picker == "picker"
    assert shelf.keep("long-2", live)["warehouse"] != version["warehouse"]


def test_no_forecasts_at_the_start_means_none_to_the_end(tmp_path: Any) -> None:
    shelf = data.Shelf(MemoryBlobs(), tmp_path / "worker")
    version = shelf.keep("long-1", sources(tmp_path, b"sales", None))
    assert version["forecasts"] == "none"
    assert shelf.open("long-1", version, sources(tmp_path, b"sales", b"later")).forecasts is None


def test_a_kept_file_that_is_gone_is_an_error_and_never_the_live_one(tmp_path: Any) -> None:
    shelf = data.Shelf(MemoryBlobs(), tmp_path / "worker")
    version = shelf.keep("long-1", sources(tmp_path, b"sales", None))
    shelf.blobs.files.clear()
    with pytest.raises(RuntimeError, match="gone"):
        shelf.open("long-1", version, sources(tmp_path, b"NEW sales", None))


def test_a_release_that_changes_a_definition_is_named(monkeypatch: Any, tmp_path: Any) -> None:
    now = data.version_of(sources(tmp_path, b"sales", None))
    other = tmp_path / "metrics.yaml"
    other.write_text("another meaning", encoding="utf-8")
    monkeypatch.setattr(data, "DEFINITIONS", (other,))
    after = data.version_of(sources(tmp_path, b"NEW sales", None))
    assert data.changed(now, now) == [] and data.changed(now, after) == ["the metric definitions"]


def test_the_limits_file_is_checked() -> None:
    limits = rules.load()
    assert (limits.stale_rounds, limits.past_cases) == (3, 3)
    with pytest.raises(ValueError, match="writer_usd"):
        rules.LongRules.model_validate({**limits.model_dump(), "writer_usd": 1.0})
    with pytest.raises(ValueError):
        rules.LongRules.model_validate({**limits.model_dump(), "typo": 1})


def test_no_reader_named_means_nobody_and_not_set_means_everybody(monkeypatch: Any) -> None:
    monkeypatch.delenv("SALES_DATA_READERS", raising=False)
    assert rules.data_readers() == ["all"]
    monkeypatch.setenv("SALES_DATA_READERS", " , ")
    assert rules.data_readers() == ["-"]
    monkeypatch.setenv("SALES_DATA_READERS", "sales, board")
    assert rules.data_readers() == ["board", "sales"]


@needs_aw
@pytest.mark.filterwarnings("ignore::UserWarning")
def test_results_read_back_the_same() -> None:
    from investigate_helpers import RoleFake, make_run

    from agentic_reporting.agents.investigation import code_first
    from agentic_reporting.agents.investigation.graph import attempt
    run = make_run(FALL, RoleFake())
    tasks, _, _ = code_first.round1(run)
    result = attempt(run, tasks[0])
    assert result.found
    assert codec.result_from(json.loads(json.dumps(codec.result_to(result)))) == result
    assert codec.task_from(json.loads(json.dumps(codec.task_to(tasks[0])))) == tasks[0]


# --- the worker ------------------------------------------------------------------------------------

def test_the_handler_logs_ids_and_raises_the_error_again(monkeypatch: Any, capsys: Any) -> None:
    from agentic_reporting.agents.investigation.long import handler
    monkeypatch.setattr(handler, "_bench", lambda: None)
    monkeypatch.setattr(handler, "run_step", lambda bench, event: {"go": "on"})
    event = {"step": "check", "job": "long-1", "owner": "u:asha", "round": 2}
    assert handler.handler(event) == {"go": "on"}
    monkeypatch.setattr(handler, "run_step", lambda bench, event: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        handler.handler(event)
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [(line["step"], line["go"], line["error"]) for line in lines] == [
        ("check", "on", None), ("check", None, "ZeroDivisionError")]
    assert "asha" not in json.dumps(lines)
