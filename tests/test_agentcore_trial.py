"""The trial's script (eval/agentcore_trial.py), offline: both sides are the real agent with local keys."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("a2a")
pytest.importorskip("jwt")
pytest.importorskip("statsforecast")

from demand_helpers import AGENT, RESOURCE, Kit  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from demand_agent import agentcore, worker  # noqa: E402
from demand_agent.app import build_app  # noqa: E402
from demand_agent.note import NoteFake  # noqa: E402
from eval import agentcore_trial as trial  # noqa: E402

DB = Path(__file__).resolve().parent.parent / "samples" / "adventureworks.sqlite"
pytestmark = [pytest.mark.skipif(not DB.is_file(), reason="needs samples/adventureworks.sqlite"),
              pytest.mark.filterwarnings("ignore")]


class LocalTokens:
    """What Cognito's token endpoint would give, signed with the test key."""

    def __init__(self, kit: Kit) -> None:
        self.kit = kit

    def token(self, scope: str) -> str:
        return self.kit.keys.agent_token(AGENT, [f"{RESOURCE}/{scope}"])


@pytest.fixture(scope="module")
def built():
    from demand_agent.sample import sample
    return sample(DB)


def place(name: str, kit: Kit, built, **changed) -> trial.Place:
    reviews = worker.WorkerDeps(store=kit.store, forecast_store=lambda: built.store, warehouse=lambda: DB,
                                provider=NoteFake, **{"retest": built.retest, **changed})
    running = agentcore.Running()
    deps = kit.deps(agentcore.thread_dispatch(lambda event: worker.run_event(event, reviews), running))
    app = agentcore.on_agentcore(build_app(deps), running)
    return trial.Place(name, "http://testserver/", LocalTokens(kit), TestClient(app))


def run(built, **changed_on_agentcore) -> dict:
    kit, other = Kit(), Kit()
    people = trial.People(kit.user("requester"), kit.user("planner", ["demand-planner"]))
    sides = {"agentcore": place("agentcore", kit, built, **changed_on_agentcore),
             "lambda": place("lambda", other, built)}
    waits = ("Components", "2013-06")
    return {"places": {name: trial.measure(side, [("total", "2013-06")], waits, people)
                       for name, side in sides.items()}}


def test_two_equal_sides_agree_and_every_rule_is_kept(built, monkeypatch) -> None:
    monkeypatch.setattr(trial, "AT_ONCE", 1)
    result = run(built)
    found = trial.summary(result)
    assert found["same_in_every_figure"] == found["same_decision"] == found["reviews"] == 1
    for name in ("agentcore", "lambda"):
        assert [r for r in result["places"][name]["rules"] if not r["exact"]] == []
        assert found[name]["rules_kept"] == found[name]["rules"] == 9


def test_a_side_with_other_numbers_is_not_the_same(built, monkeypatch) -> None:
    monkeypatch.setattr(trial, "AT_ONCE", 1)

    def other_numbers(panel, name, fn):
        frame = built.retest(panel, name, fn).copy()
        frame["p50"] = frame["p50"] * 1.1
        return frame
    found = trial.summary(run(built, retest=other_numbers))
    assert (found["same_decision"], found["same_in_every_figure"], found["reviews"]) == (0, 0, 1)


def test_an_unexpected_answer_is_written_down_and_the_run_goes_on(built, monkeypatch) -> None:
    monkeypatch.setattr(trial, "_opened", lambda reply: (_ for _ in ()).throw(trial.Unexpected("HTTP 500")))
    found = run(built)["places"]["agentcore"]
    assert found["reviews"][0]["error"] == "Unexpected: HTTP 500"
    assert found["rules"][-1] == {"rule": "sign-off", "expected": [], "got": ["Unexpected: HTTP 500"],
                                  "refused": False, "exact": False}


def test_the_months_are_ones_the_agent_reviews() -> None:
    cases = trial.accepted_cases(6)
    assert len(set(cases)) == 6
    assert ("total", "2013-06") in trial.accepted_cases(20)
