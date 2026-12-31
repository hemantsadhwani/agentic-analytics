"""The Neptune client's retries, offline: a fake client that fails a set number of times.

Seen on a dev deploy (31 Dec 2026): Neptune answered the load's first query with "502: Bad Gateway",
three times within seconds (botocore's own tries), and answered normally minutes later. A patient
caller (the load command) waits and asks again; every other caller fails at once, as before.
"""

from __future__ import annotations

import io
import json
from typing import Any

import pytest
from botocore.exceptions import ClientError

from agentic_reporting.data import graphdb
from agentic_reporting.data.graphdb import backends, cli

ROWS = [{"x": 1}]


def _error(status: int, code: str, message: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": message},
                        "ResponseMetadata": {"HTTPStatusCode": status}}, "ExecuteQuery")


BAD_GATEWAY = _error(502, "502", "Bad Gateway")
RESUBMIT = _error(500, "InternalServerException", "Please resubmit the query")
DENIED = _error(403, "AccessDeniedException", "not allowed")


class FakeNeptune:
    """Raises ``failures`` in order, then answers ``ROWS``; counts the calls."""

    def __init__(self, *failures: ClientError) -> None:
        self.failures, self.calls = list(failures), 0

    def execute_query(self, **_: Any) -> dict[str, Any]:
        self.calls += 1
        if self.failures:
            raise self.failures.pop(0)
        return {"payload": io.BytesIO(json.dumps({"results": ROWS}).encode())}


@pytest.fixture
def waits(monkeypatch) -> list[float]:
    """The seconds the client asked to sleep; nothing really sleeps."""
    slept: list[float] = []
    monkeypatch.setattr(backends.time, "sleep", slept.append)
    return slept


def test_a_patient_caller_waits_through_a_502_and_gets_its_rows(waits, capsys) -> None:
    client = FakeNeptune(BAD_GATEWAY, BAD_GATEWAY)
    rows = graphdb.NeptuneBackend("g-test", client=client, patient=True).read("RETURN 1 AS x")
    assert rows == ROWS
    assert client.calls == 3
    assert waits == [5.0, 10.0]
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert lines == [{"event": "graph_wait", "status": 502, "wait_s": 5.0},
                     {"event": "graph_wait", "status": 502, "wait_s": 10.0}]


def test_a_patient_caller_gives_up_after_its_last_wait(waits) -> None:
    patience = backends.NeptuneBackend.GATEWAY_WAITS_S
    client = FakeNeptune(*[BAD_GATEWAY] * (len(patience) + 1))
    with pytest.raises(graphdb.GraphError) as failure:
        graphdb.NeptuneBackend("g-test", client=client, patient=True).write("RETURN 1 AS x")
    assert failure.value.code == "502"
    assert client.calls == len(patience) + 1
    assert waits == list(patience)
    assert sum(patience) == 95.0


def test_any_other_caller_fails_at_once_on_a_502(waits) -> None:
    client = FakeNeptune(BAD_GATEWAY)
    with pytest.raises(graphdb.GraphError) as failure:
        graphdb.NeptuneBackend("g-test", client=client).read("RETURN 1 AS x")
    assert failure.value.code == "502"
    assert client.calls == 1
    assert waits == []


def test_please_resubmit_is_still_retried_four_times_by_everybody(waits) -> None:
    client = FakeNeptune(RESUBMIT, RESUBMIT, RESUBMIT)
    assert graphdb.NeptuneBackend("g-test", client=client).read("RETURN 1 AS x") == ROWS
    assert waits == [0.5, 1.0, 2.0]

    client = FakeNeptune(RESUBMIT, RESUBMIT, RESUBMIT, RESUBMIT)
    with pytest.raises(graphdb.GraphError):
        graphdb.NeptuneBackend("g-test", client=client).read("RETURN 1 AS x")
    assert client.calls == 4


def test_patience_does_not_retry_a_refusal(waits) -> None:
    client = FakeNeptune(DENIED)
    with pytest.raises(graphdb.GraphError) as failure:
        graphdb.NeptuneBackend("g-test", client=client, patient=True).read("RETURN 1 AS x")
    assert failure.value.code == "AccessDeniedException"
    assert client.calls == 1
    assert waits == []


def test_the_load_command_asks_for_a_patient_client(monkeypatch, tmp_path) -> None:
    asked: list[bool] = []

    class Stop(Exception):
        pass

    def connect(patient: bool = False) -> Any:
        asked.append(patient)
        raise Stop

    monkeypatch.setenv("NEPTUNE_GRAPH_ID", "g-test")
    monkeypatch.setattr(cli, "build_lpg", lambda db: None)
    monkeypatch.setattr(cli, "connect_backend", connect)
    with pytest.raises(Stop):
        cli.main(["--db", str(tmp_path / "none.sqlite")])
    assert asked == [True]


def test_connect_backend_is_not_patient_unless_asked(monkeypatch) -> None:
    monkeypatch.setenv("NEPTUNE_GRAPH_ID", "g-test")
    monkeypatch.setattr(backends.NeptuneBackend, "__init__",
                        lambda self, graph_id, patient=False: setattr(self, "seen", (graph_id, patient)))
    assert graphdb.connect_backend().seen == ("g-test", False)
    assert graphdb.connect_backend(patient=True).seen == ("g-test", True)
