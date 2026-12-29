"""The worker (``demand_agent/worker.py``, ADR-0036): one review from the agent's own data.

Runs against a real forecast store, built once per session from AdventureWorks by the real
pipeline (``eval.demand_sample``, about 30 s), and the pipeline's own backtest frame as the
re-test (the worker re-tests with exactly that backtest, one model at a time). Every other step
is real: the refusals, both integrity checks, the verdict, the checked note (``NoteFake``) and
the conditional writes. Skipped without ``samples/adventureworks.sqlite``.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import uuid
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("a2a")

from a2a.types import Task, TaskState, TaskStatus  # noqa: E402
from google.protobuf.json_format import MessageToDict  # noqa: E402

from demand_agent import rules, worker  # noqa: E402
from demand_agent.contracts import Refusal, from_wire  # noqa: E402
from demand_agent.note import NoteFake  # noqa: E402
from demand_agent.parts import ARTIFACT, verdict_of  # noqa: E402
from demand_agent.taskstore import ReviewStore, SqliteTable  # noqa: E402
from demand_agent.worker import DONE, FAILED_TWICE, READY, WorkerDeps, review  # noqa: E402
from forecasting import models as fmodels  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "samples" / "adventureworks.sqlite"
pytestmark = [pytest.mark.skipif(not DB.is_file(), reason="needs samples/adventureworks.sqlite"),
              pytest.mark.filterwarnings("ignore::UserWarning")]
S = TaskState
TRACE = "trace-worker-0001"


@pytest.fixture(scope="session")
def built():
    from eval.demand_sample import sample
    return sample(DB)


def q(store: Path, sql: str, *args: Any) -> tuple:
    with sqlite3.connect(f"file:{store.resolve().as_posix()}?mode=ro", uri=True) as c:
        return c.execute(sql, args).fetchone()


@pytest.fixture(scope="session")
def pairs(built) -> dict[str, tuple[str, str]]:
    """One (series, month) per outcome, chosen by SQL on the store (not by the worker)."""
    step1 = ("FROM forecast_history h JOIN series s USING (series_id) WHERE h.step = 1 AND "
             "s.status = 'ok' AND ")
    outside = q(built.store, f"SELECT series_id, period {step1} (h.actual < h.p10 OR "
                             "h.actual > h.p90) AND series_id = 'total' ORDER BY period")
    inside = q(built.store, f"SELECT series_id, period {step1} h.actual BETWEEN h.p10 AND h.p90 "
                            "ORDER BY period, series_id")
    short = q(built.store, "SELECT series_id FROM series WHERE status != 'ok' ORDER BY series_id")
    assert outside and inside and short
    assert q(built.store, "SELECT 1 FROM forecast_history WHERE series_id = 'total' AND "
                          "period = '2012-01' AND step = 1") is None
    return {"accepted": tuple(outside), "inside_band": tuple(inside),
            "too_short": (short[0], "2013-06"), "no_record": ("total", "2012-01"),
            "unknown_series": ("Gadgets|Atlantis", "2013-06"),
            # one pair per verdict on the sample store (the first is "accepted": total 2013-06)
            "watch": ("total", "2013-06"), "re_evaluate": ("Components", "2013-06"),
            "keep": ("Bikes|United Kingdom", "2013-09")}


class Recording(ReviewStore):
    """The real store, recording every write the worker asks for: (state, text, written)."""

    def __init__(self) -> None:
        super().__init__(SqliteTable(":memory:"))
        self.writes: list[tuple[str, str, bool]] = []

    def move(self, task: Task) -> bool:
        ok = super().move(task)
        parts = task.status.message.parts
        text = parts[0].text if parts and parts[0].HasField("text") else ""
        self.writes.append((S.Name(task.status.state), text, ok))
        return ok


class Retest:
    """The sample's re-test, counted; ``fail`` raises on those call numbers (1-based)."""

    def __init__(self, built, fail: set[int] | None = None, on_call=None) -> None:
        self.built, self.fail, self.on_call, self.n = built, fail or set(), on_call, 0

    def __call__(self, panel, name, fn):
        self.n += 1
        if self.on_call:
            self.on_call(self.n)
        if self.n in self.fail:
            raise RuntimeError(f"boom on call {self.n}")
        return self.built.retest(panel, name, fn)


def new_task(store: ReviewStore, series: str, period: str, requester: str = "alice") -> str:
    task = Task(id=str(uuid.uuid4()), context_id=str(uuid.uuid4()),
                status=TaskStatus(state=S.TASK_STATE_SUBMITTED))
    task.metadata.update({"traceId": TRACE, "seriesId": series, "period": period,
                          "requestedBy": requester, "contractVersion": 1})
    store.create(task)
    return task.id


def deps(built, store: ReviewStore, **over: Any) -> WorkerDeps:
    kw: dict[str, Any] = {"store": store, "forecast_store": lambda: built.store,
                          "warehouse": lambda: DB, "provider": NoteFake,
                          "retest": Retest(built)}
    return WorkerDeps(**{**kw, **over})


def status_text(task: Task) -> str:
    return task.status.message.parts[0].text


def test_a_review_reads_a_forecast_store_that_is_in_the_warehouse(built, pairs, tmp_path) -> None:
    """The store file then holds no row, only the name of the schema (ADR-0050)."""
    from warehouse_helpers import empty_warehouse

    from agentic_reporting.data.warehouse_write import Readers
    from forecasting.warehouse_store import publish
    path = tmp_path / "forecast_store.sqlite"
    path.write_bytes(built.store.read_bytes())
    with empty_warehouse() as url:
        publish(path, "run-1", url, Readers())
        store = Recording()
        for code, end in (("accepted", "TASK_STATE_COMPLETED"), ("inside_band", "TASK_STATE_REJECTED")):
            task_id = new_task(store, *pairs[code])
            assert review(task_id, TRACE, deps(built, store, forecast_store=lambda: path)) == end


# --- refusals: the agent's own data decides ----------------------------------------------------

@pytest.mark.parametrize("code", ["unknown_series", "too_short", "no_record", "inside_band"])
def test_each_refusal_ends_rejected_with_the_refusal_part(built, pairs, code) -> None:
    store = Recording()
    task_id = new_task(store, *pairs[code])
    d = deps(built, store)
    assert review(task_id, TRACE, d) == "TASK_STATE_REJECTED"
    task = store.load(task_id)
    assert task.status.state == S.TASK_STATE_REJECTED
    parts = task.status.message.parts
    assert len(parts) == 1 and parts[0].HasField("data")
    refusal = Refusal.model_validate(from_wire(MessageToDict(parts[0].data)))
    assert refusal.code == code and refusal.review_id is None
    assert pairs[code][0] not in refusal.message           # nothing of the request is echoed
    assert d.retest.n == 0 and not task.artifacts
    assert [w[0] for w in store.writes] == ["TASK_STATE_REJECTED"]   # refused before any work


# --- an outside-band month: the whole review ---------------------------------------------------

@pytest.fixture(scope="module")
def accepted(built, pairs):
    store = Recording()
    task_id = new_task(store, *pairs["accepted"])
    d = deps(built, store)
    state = review(task_id, TRACE, d)
    return state, store, task_id, d


def test_an_outside_band_watch_month_is_completed_by_the_agent_itself(accepted, pairs) -> None:
    """total, June 2013 is a "watch": it asks nobody to do anything, so no sign-off."""
    state, store, task_id, _ = accepted
    assert pairs["accepted"] == pairs["watch"]
    assert state == "TASK_STATE_COMPLETED"
    task = store.load(task_id)
    assert task.status.state == S.TASK_STATE_COMPLETED and status_text(task) == DONE
    assert [a.artifact_id for a in task.artifacts] == [ARTIFACT]
    v = verdict_of(task)                              # validates against the contract
    assert v is not None and v.review_id == task_id and v.requested_by == "alice"
    assert v.verdict == "watch" and v.sign_off is None
    assert v.note_source == "model" and v.model_calls == 1 and v.cost_usd == 0.0


def test_the_progress_is_written_model_by_model_in_order(accepted) -> None:
    _, store, _, d = accepted
    names = list(fmodels.select("all"))
    texts = [w[1] for w in store.writes]
    assert texts == (["Reading the sales history"]
                     + [f"Re-testing model {i} of {len(names)}: {n}" for i, n in enumerate(names, 1)]
                     + [DONE])
    assert [w[0] for w in store.writes] == (["TASK_STATE_WORKING"] * (len(names) + 1)
                                            + ["TASK_STATE_COMPLETED"])
    assert all(w[2] for w in store.writes) and d.retest.n == len(names)


# --- the two endings, by a fixed rule (rules.SIGN_OFF) ------------------------------------------

def _ready_lines(out: str) -> list[dict]:
    return [line for line in _lines(out) if line["event"] == "demand_worker_ready"]


ENDINGS = {  # verdict: (state, status text, sign_off in the log)
    "re_evaluate": ("TASK_STATE_INPUT_REQUIRED", READY, "planner"),
    "watch": ("TASK_STATE_COMPLETED", DONE, "none"),
    "keep": ("TASK_STATE_COMPLETED", DONE, "none"),
}


def test_only_a_model_review_verdict_waits_for_a_planner() -> None:
    assert frozenset({"re_evaluate"}) == rules.SIGN_OFF


@pytest.mark.parametrize("verdict", list(ENDINGS))
def test_each_verdict_ends_as_the_sign_off_rule_says(built, pairs, capsys, verdict) -> None:
    store = Recording()
    task_id = new_task(store, *pairs[verdict])
    state, text, sign_off = ENDINGS[verdict]
    assert review(task_id, TRACE, deps(built, store)) == state
    task = store.load(task_id)
    assert S.Name(task.status.state) == state and status_text(task) == text
    v = verdict_of(task)
    assert v.verdict == verdict and (v.series_id, v.period) == pairs[verdict]
    assert v.sign_off is None                         # the worker never signs
    assert [a.artifact_id for a in task.artifacts] == [ARTIFACT]
    assert store.writes[-1] == (state, text, True)    # verdict and ending: one write
    (ready,) = _ready_lines(capsys.readouterr().out)
    assert (ready["verdict"], ready["sign_off"], ready["task_id"]) == (verdict, sign_off, task_id)


@pytest.mark.parametrize(("sign_off", "state", "text"), [
    (frozenset({"watch"}), "TASK_STATE_INPUT_REQUIRED", READY),
    (frozenset(), "TASK_STATE_COMPLETED", DONE),
])
def test_the_ending_follows_the_rule_not_the_verdict_word(built, pairs, monkeypatch, sign_off,
                                                          state, text) -> None:
    """The same "watch" review ends as ``rules.SIGN_OFF`` says, whatever that set holds."""
    monkeypatch.setattr(rules, "SIGN_OFF", sign_off)
    store = Recording()
    task_id = new_task(store, *pairs["watch"])
    assert review(task_id, TRACE, deps(built, store)) == state
    task = store.load(task_id)
    assert S.Name(task.status.state) == state and status_text(task) == text
    assert verdict_of(task).verdict == "watch" and verdict_of(task).sign_off is None


def test_the_verdict_stands_on_the_store_run_and_the_stores_own_record(accepted, built,
                                                                       pairs) -> None:
    _, store, task_id, _ = accepted
    v = verdict_of(store.load(task_id))
    run_id, data_hash, champion, trained = q(
        built.store, "SELECT run_id, data_hash, model_name, trained_through FROM runs")
    assert v.basis.store_run_id == run_id and v.basis.data_hash == data_hash
    assert v.basis.trained_through == trained and v.champion == champion
    assert v.basis.models == list(fmodels.select("all")) and v.basis.origins
    assert v.models[0].model_name == champion and v.models[0].is_champion
    p10, p50, p90, actual = q(built.store, "SELECT p10, p50, p90, actual FROM forecast_history "
                                           "WHERE series_id = ? AND period = ? AND step = 1",
                              *pairs["accepted"])
    rec = v.record
    assert (rec.p10, rec.forecast_p50, rec.p90, rec.actual) == (p10, p50, p90, actual)
    assert not rec.inside_band and rec.band_level == 80
    assert (v.series_id, v.period) == pairs["accepted"]


# --- the two integrity checks ------------------------------------------------------------------

def _copy(built, tmp_path: Path, sql: str, *args: Any) -> Path:
    path = tmp_path / "forecast_store.sqlite"
    shutil.copyfile(built.store, path)
    with sqlite3.connect(path) as c:
        assert c.execute(sql, args).rowcount == 1
    return path


def test_integrity_check_1_a_changed_sales_history_fails(built, pairs, tmp_path) -> None:
    path = _copy(built, tmp_path, "UPDATE runs SET data_hash = ?", "0" * 64)
    store = Recording()
    task_id = new_task(store, *pairs["accepted"])
    d = deps(built, store, forecast_store=lambda: path)
    assert review(task_id, TRACE, d) == "TASK_STATE_FAILED"
    task = store.load(task_id)
    assert task.status.state == S.TASK_STATE_FAILED
    assert status_text(task) == ("The sales history changed since the forecast was made, so the "
                                 "review was stopped.")
    assert d.retest.n == 0 and not task.artifacts


def test_integrity_check_2_a_forecast_it_cannot_reproduce_fails(built, pairs, tmp_path) -> None:
    path = _copy(built, tmp_path, "UPDATE forecast_history SET p50 = p50 * 1.5 WHERE "
                                  "series_id = ? AND period = ? AND step = 1", *pairs["accepted"])
    store = Recording()
    task_id = new_task(store, *pairs["accepted"])
    d = deps(built, store, forecast_store=lambda: path)
    assert review(task_id, TRACE, d) == "TASK_STATE_FAILED"
    task = store.load(task_id)
    assert status_text(task) == ("The agent could not reproduce its own stored forecast for this "
                                 "month, so it does not judge it.")
    assert not task.artifacts and d.retest.n == len(fmodels.select("all"))


# --- errors, retries, cancel -------------------------------------------------------------------

def test_an_unexpected_error_is_retried_once_then_failed(built, pairs) -> None:
    store = Recording()
    task_id = new_task(store, *pairs["accepted"])
    d = deps(built, store, retest=Retest(built, fail={1, 2}))
    assert review(task_id, TRACE, d) == "TASK_STATE_FAILED"
    assert d.retest.n == 2                              # one try, one retry, no third
    task = store.load(task_id)
    assert status_text(task) == FAILED_TWICE and not task.artifacts


def test_one_unexpected_error_then_success_is_a_review(built, pairs) -> None:
    store = Recording()
    task_id = new_task(store, *pairs["accepted"])
    d = deps(built, store, retest=Retest(built, fail={1}))
    assert review(task_id, TRACE, d) == "TASK_STATE_COMPLETED"
    task = store.load(task_id)
    assert status_text(task) == DONE and verdict_of(task) is not None


def test_a_task_canceled_mid_run_is_never_overwritten(built, pairs) -> None:
    store = Recording()
    task_id = new_task(store, *pairs["accepted"])

    def cancel(n: int) -> None:
        if n == 3:
            task = store.load(task_id)
            task.status.CopyFrom(TaskStatus(state=S.TASK_STATE_CANCELED))
            assert ReviewStore.move(store, task)          # the caller's cancel, not recorded

    d = deps(built, store, retest=Retest(built, on_call=cancel))
    assert review(task_id, TRACE, d) == "stopped"
    task = store.load(task_id)
    assert task.status.state == S.TASK_STATE_CANCELED and not task.artifacts
    assert d.retest.n == 3                                # it stopped at its next write
    assert store.writes[-1] == ("TASK_STATE_WORKING", f"Re-testing model 4 of "
                                f"{len(fmodels.select('all'))}: "
                                f"{list(fmodels.select('all'))[3]}", False)


@pytest.mark.parametrize("state", [S.TASK_STATE_INPUT_REQUIRED, S.TASK_STATE_COMPLETED,
                                   S.TASK_STATE_CANCELED])
def test_a_task_no_longer_waiting_for_the_worker_is_left_alone(built, pairs, state) -> None:
    store = Recording()
    task_id = new_task(store, *pairs["accepted"])
    task = store.load(task_id)
    task.status.CopyFrom(TaskStatus(state=state))
    assert ReviewStore.move(store, task)
    before = store.load(task_id).SerializeToString()
    d = deps(built, store)
    assert review(task_id, TRACE, d) == "stopped"
    assert store.load(task_id).SerializeToString() == before and d.retest.n == 0
    assert review("no-such-task", TRACE, d) == "stopped"


def test_a_missing_forecast_store_fails(built, pairs) -> None:
    store = Recording()
    task_id = new_task(store, *pairs["accepted"])
    assert review(task_id, TRACE, deps(built, store, forecast_store=lambda: None)) == \
        "TASK_STATE_FAILED"
    assert status_text(store.load(task_id)) == ("The forecast store is not available yet, so "
                                                 "nothing was reviewed.")


def test_a_missing_warehouse_fails(built, pairs) -> None:
    store = Recording()
    task_id = new_task(store, *pairs["accepted"])
    assert review(task_id, TRACE, deps(built, store, warehouse=lambda: None)) == \
        "TASK_STATE_FAILED"
    assert status_text(store.load(task_id)) == ("The sales history is not available, so nothing "
                                                "was reviewed.")


def test_no_note_model_means_the_codes_note(built, pairs) -> None:
    def broken() -> Any:
        raise RuntimeError("no model in this region")

    store = Recording()
    task_id = new_task(store, *pairs["accepted"])
    assert review(task_id, TRACE, deps(built, store, provider=broken)) == \
        "TASK_STATE_COMPLETED"
    v = verdict_of(store.load(task_id))
    assert v.note_source == "code" and v.note == " ".join(v.reasons) and v.model_calls == 0


# --- the Lambda handler ------------------------------------------------------------------------

@pytest.mark.parametrize("event", [{}, {"task_id": ""}, {"trace_id": TRACE}])
def test_the_handler_ignores_an_event_with_no_task_id(monkeypatch, capsys, event) -> None:
    def never() -> WorkerDeps:
        raise AssertionError("no deps may be built for an event with no task")

    monkeypatch.setattr(worker, "cloud_deps", never)
    assert worker.handler(event) == {"task_id": None, "state": "ignored"}
    assert '"event": "demand_worker_bad_event"' in capsys.readouterr().out


def test_the_handler_runs_one_review(built, pairs, monkeypatch) -> None:
    store = Recording()
    task_id = new_task(store, *pairs["unknown_series"])
    monkeypatch.setattr(worker, "cloud_deps", lambda: deps(built, store))
    assert worker.handler({"task_id": task_id, "trace_id": TRACE}) == {
        "task_id": task_id, "state": "TASK_STATE_REJECTED"}


# --- logs ----------------------------------------------------------------------------------------

def _lines(out: str) -> list[dict]:
    return [json.loads(line) for line in out.splitlines() if line.startswith('{"at"')]


@pytest.mark.parametrize("passed", [TRACE, None])
def test_every_log_line_carries_the_trace_id(built, pairs, capsys, passed) -> None:
    """The front door passes the trace id in the event; without it, the stored one is used."""
    for code in ("accepted", "inside_band"):
        store = Recording()
        review(new_task(store, *pairs[code]), passed, deps(built, store))
    store = Recording()
    review(new_task(store, *pairs["accepted"]), passed,
           deps(built, store, retest=Retest(built, fail={1, 2})))
    lines = _lines(capsys.readouterr().out)
    events = {line["event"] for line in lines}
    assert {"demand_worker_started", "demand_worker_ready", "demand_worker_rejected",
            "demand_worker_error", "demand_worker_failed"} <= events
    assert all(line["trace_id"] == TRACE for line in lines), [
        line for line in lines if line["trace_id"] != TRACE]
    assert all(line["task_id"] for line in lines)
