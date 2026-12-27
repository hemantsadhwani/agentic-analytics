"""A worker is stopped halfway and the job still finishes (ADR-0049).

One investigation is run to its end and everything it stored is kept as the reference. Then the
same investigation is run again for every write a step makes: once with the worker stopped just
BEFORE that write (its work is lost) and once just AFTER it (its answer is lost). The state machine
is the definition Terraform deploys, so what tries again is the deployed ``Retry``, not this test.
At the end everything stored must equal the reference: same answer, same findings, same past case,
nothing kept twice, nothing counted twice in the books.
"""

from __future__ import annotations

import threading
from typing import Any

import pytest
from investigate_helpers import AW, documents, rag
from long_helpers import FALL, World, fixed_ids, remember_queries, steady

from eval.state_machine import Died

pytestmark = [pytest.mark.skipif(not AW.is_file(), reason="needs samples/adventureworks.sqlite"),
              pytest.mark.filterwarnings("ignore::UserWarning")]

WRITES = {"store": {"put", "add", "delete"}, "blobs": {"put"}, "vectors": {"put_vectors", "delete_vectors"},
          "budget": {"spend_once"}, "states": {"start_execution", "send_task_success"}}


class Hand:
    """Sees every write a step makes, and stops the worker at one of them, once."""

    def __init__(self, target: tuple[Any, ...] | None = None, when: str = "") -> None:
        self.target, self.when = target, when
        self.seen: list[tuple[Any, ...]] = []
        self.stopped = 0
        self.in_a_step = threading.local()
        self._lock = threading.Lock()

    def wrap(self, name: str, thing: Any) -> Any:
        return _Watched(self, name, thing)

    def write(self, ident: tuple[Any, ...], do: Any) -> Any:
        if not getattr(self.in_a_step, "yes", False):
            return do()                              # the API's own write, not a step's
        with self._lock:
            if ident not in self.seen:
                self.seen.append(ident)
            hit = ident == self.target and not self.stopped
            self.stopped += hit
        if hit and self.when == "before":
            raise Died
        out = do()
        if hit:
            raise Died
        return out


class _Watched:
    def __init__(self, hand: Hand, name: str, thing: Any) -> None:
        self._hand, self._name, self._thing = hand, name, thing

    def __getattr__(self, method: str) -> Any:
        real = getattr(self._thing, method)
        if method not in WRITES[self._name]:
            return real

        def call(*args: Any, **named: Any) -> Any:
            return self._hand.write(_ident(self._name, method, args, named), lambda: real(*args, **named))
        return call


def _ident(name: str, method: str, args: tuple[Any, ...], named: dict[str, Any]) -> tuple[Any, ...]:
    """Which write it is: the same for the same write of another run."""
    if name == "store":
        progress = args[3] if args[1] == "long_progress" else {}
        return (name, method, *args[:3], progress.get("status"), progress.get("doing"), progress.get("round"))
    if name in ("blobs", "budget"):
        return (name, method, args[0].split("-")[0] if name == "blobs" else args[0])
    return (name, method)


def play(hand: Hand, ids: Any, after_step: Any = None) -> dict[str, Any]:
    """One investigation from the question to the approval, with ``hand`` at the workers."""
    planner = steady(RagAnswer=[rag()] * 200)
    fixed_ids(ids)
    world = World(planner=planner, docs=documents(planner), wrap=hand.wrap,
                  inline_bytes=8_000)                     # so some results are files, some are not
    plain = world.step

    def step(payload: dict[str, Any]) -> dict[str, Any]:
        hand.in_a_step.yes = True
        try:
            out = plain(payload)
            if after_step is not None:
                after_step(world, payload)
            return out
        finally:
            hand.in_a_step.yes = False

    world.machine.invoke = step
    first = world.finished(question=FALL)
    second = world.start("ben", FALL)                     # it finds the first one as a past case
    ended = world.run(second)
    assert world.machine.waits(second), ended.error
    assert [case["holds"] for case in world.answer(second, "ben")["similar"]] == [True]
    ended = world.decide("ben", second, "reject")
    assert ended.status == "SUCCEEDED", (ended.path, ended.error)
    assert world.progress(first)["status"] == "approved"
    return world.everything()


@pytest.fixture(scope="module")
def ids() -> Any:
    with pytest.MonkeyPatch.context() as patch:
        remember_queries(patch)
        yield patch


@pytest.fixture(scope="module")
def reference(ids: Any) -> tuple[list[tuple[Any, ...]], dict[str, Any]]:
    hand = Hand()
    return hand.seen, play(hand, ids)


def test_the_reference_run_writes_at_every_step(reference: Any) -> None:
    seen, stored = reference
    kept = [write[4] for write in seen if write[0] == "store" and write[3] == "long_step"]
    assert {key.split(".")[1] for key in kept} == {"start", "choose", "test", "check", "save", "write"}
    assert stored["vectors"] and stored["files"] and len(seen) > 40
    assert {name for name, *_ in seen} == set(WRITES) - {"states"}      # that one: the next test


@pytest.mark.parametrize("when", ["before", "after"])
def test_a_worker_stopped_at_any_write_changes_nothing(reference: Any, ids: Any, when: str) -> None:
    seen, stored = reference
    for target in seen:
        hand = Hand(target, when)
        again = play(hand, ids)
        assert hand.stopped == 1, target
        assert again == stored, f"stopped {when} {target}"


@pytest.mark.parametrize("when", ["before", "after"])
def test_a_worker_stopped_while_it_wakes_the_job_itself(ids: Any, when: str) -> None:
    """The person stopped the job just before it could wait: ``ask`` then answers its own token."""
    hand = Hand(("states", "send_task_success"), when)
    fixed_ids(ids)
    world = World(planner=steady(), wrap=hand.wrap)
    plain = world.step

    def step(payload: dict[str, Any]) -> dict[str, Any]:
        if payload["step"] == "ask" and not world.bench.records.said(world.job(job)):
            world.desk.cancel(world.caller("asha"), job)
        hand.in_a_step.yes = True
        try:
            return plain(payload)
        finally:
            hand.in_a_step.yes = False

    world.machine.invoke = step
    job = world.start()
    ended = world.run(job)
    assert hand.stopped == 1
    assert ended.status == "SUCCEEDED" and world.progress(job)["status"] == "cancelled"


def test_every_answer_of_a_worker_is_lost_once(reference: Any, ids: Any) -> None:
    """The step finished, but its worker stopped before Step Functions heard of it."""
    lost: set[str] = set()

    def lose_the_first_answer(world: World, payload: dict[str, Any]) -> None:
        name = repr(sorted((k, v) for k, v in payload.items() if k != "token"))
        if name not in lost:
            lost.add(name)
            raise Died

    assert play(Hand(), ids, lose_the_first_answer) == reference[1]
    assert len(lost) > 20


def test_every_step_may_come_twice_and_late(reference: Any, ids: Any) -> None:
    """After each step, every earlier step of the same job arrives once more."""
    def repeat(world: World, payload: dict[str, Any]) -> None:
        for earlier in list(world.invoked):
            if earlier["job"] == payload["job"] and "token" not in earlier:
                world.step(dict(earlier))
                world.invoked.pop()

    assert play(Hand(), ids, repeat) == reference[1]


def test_the_same_on_the_real_store_interface(ids: Any, monkeypatch: Any) -> None:
    """DynamoDB and S3 (``moto``): real number types, real item sizes, real conditional writes."""
    boto3, moto = pytest.importorskip("boto3"), pytest.importorskip("moto")
    from agentic_reporting.blobs import open_blobs
    from agentic_reporting.store.dynamodb import DynamoStore, table_definition
    for name, value in (("AWS_DEFAULT_REGION", "ap-south-1"), ("AWS_ACCESS_KEY_ID", "test"),
                        ("AWS_SECRET_ACCESS_KEY", "test")):
        monkeypatch.setenv(name, value)
    with moto.mock_aws():
        boto3.client("dynamodb").create_table(**table_definition("state"))
        boto3.client("s3").create_bucket(
            Bucket="files", CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
        world = World(store=DynamoStore("state"), inline_bytes=8_000)
        world.bench.ledger.blobs = world.desk.ledger.blobs = open_blobs("s3://files/reports")
        job = world.finished()
        assert world.view("asha", job).status == "approved"
        assert world.desk.case(world.caller("ben"), job).place.startswith("United Kingdom")
        assert boto3.client("s3").list_objects_v2(Bucket="files", Prefix="reports/long/")["KeyCount"] > 0
        world.desk.delete_case(world.caller("asha"), job)
        assert world.desk.my_cases(world.caller("asha")).cases == []
