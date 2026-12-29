"""The release gate, offline: what it measures, what it refuses, what it keeps and what it costs."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agentic_reporting.agents.report import draft
from agentic_reporting.core import agent_manifest, prompts, release_record
from agentic_reporting.core.blobs import LocalBlobs
from agentic_reporting.core.providers import fake
from agentic_reporting.core.quality import SCORE_HISTORY
from eval import gate_questions, recorded, release_gate
from eval.gate_questions import Bench, GateError, load_gate
from eval.gate_records import AgentResult, Releases, Scores
from eval.purse import Purse, PurseEmpty
from eval.release_gate import agents_with_questions

NEW, LAST = "release-abc1234", "release-9f8e7d6"


@pytest.fixture
def store(tmp_path: Path) -> LocalBlobs:
    return LocalBlobs(tmp_path / "releases-store")


def put_release(store: LocalBlobs, name: str, record: dict[str, Any]) -> None:
    body = json.dumps({**record, "release": name, "commit": "c"}).encode()
    store.put(f"releases/{name.removeprefix('release-')}/release.json", body, "application/json")


def put_scores(store: LocalBlobs, name: str, **scores: float) -> None:
    """What the gate measured for ``name``, its last release; the history is not touched."""
    now = datetime.now(UTC)
    agents = {agent: AgentResult(score=score, pass_mark=1.0, questions=4, wrong={}, measured_at=now,
                                 measured_in=name) for agent, score in scores.items()}
    kept = Scores(release=name, compared_with=None, gated_at=now, passed=True, spent_usd=0.0, agents=agents)
    store.put(f"releases/{name.removeprefix('release-')}/scores.json", kept.model_dump_json().encode(),
              "application/json")


def last_with_another_report_prompt(store: LocalBlobs) -> None:
    """A last release that differs from today's files in one thing: the report agent's prompt."""
    record = release_record.build_record()
    put_release(store, NEW, record)
    old = json.loads(json.dumps(record))
    old["agents"]["report"]["prompts"]["draft"] = "000000000000"
    put_release(store, LAST, old)
    put_scores(store, LAST, **dict.fromkeys(record["agents"], 1.0))


def run_gate(store: LocalBlobs, *more: str) -> int:
    where = ["--release", NEW, "--store", store.root.as_uri(), "--last", LAST]
    return release_gate.main(["--fake", *where, *more])


class FollowsItsPrompt(fake.FactsFakeProvider):
    """A stand-in for a real model: without the rules of the prompt it makes its numbers up."""

    def complete(self, *, system: str, **call: Any) -> Any:
        reply = super().complete(system=system, **call)
        if "FACTS" in system.upper():
            return reply
        bad = reply.parsed.model_copy(update={"text": "Sales rose by 123,456.7.", "numbers_used": []})
        return reply.model_copy(update={"parsed": bad, "text": bad.model_dump_json()})


# --- what is measured ---------------------------------------------------------------------------------

def test_a_changed_prompt_is_measured_and_every_other_score_is_kept(store: LocalBlobs, capsys: Any) -> None:
    last_with_another_report_prompt(store)
    assert run_gate(store) == 0
    results = Releases(store).results(NEW)
    assert set(results) == set(agents_with_questions(release_record.build_record()["agents"]))
    assert {agent for agent, result in results.items() if result.measured_in == NEW} == {"report"}
    assert "to measure: report" in capsys.readouterr().out


def test_an_unchanged_release_measures_nothing_and_costs_nothing(
        store: LocalBlobs, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    last_with_another_report_prompt(store)
    put_release(store, LAST, release_record.build_record())
    monkeypatch.setattr(release_gate, "ask", lambda *_: pytest.fail("a question was asked"))
    assert run_gate(store) == 0
    out = capsys.readouterr().out
    assert "to measure: no agent" in out and "spent $0.0000" in out
    assert Releases(store).history() == []                     # nothing was measured, so nothing is added


def test_a_planted_bad_prompt_is_refused(store: LocalBlobs, monkeypatch: pytest.MonkeyPatch, capsys: Any,
                                         tmp_path: Path) -> None:
    last_with_another_report_prompt(store)
    monkeypatch.setattr(fake, "FactsFakeProvider", FollowsItsPrompt)
    assert run_gate(store) == 0                                # the good prompt passes with the same model
    monkeypatch.setattr(draft, "DRAFT_PROMPT", replace(draft.DRAFT_PROMPT, text="Write a poem about bikes."))
    prod = tmp_path / "prod"
    assert run_gate(store, "--publish", prod.as_uri()) == 1
    result = Releases(store).results(NEW)["report"]
    assert result.score == 0.0 and set(result.wrong) == {"summary", "revenue_by_region", "top_products",
                                                         "month_on_month"}
    assert "RELEASE GATE REFUSED: below the pass mark: report" in capsys.readouterr().out
    assert not prod.exists()                                   # prod's page never shows a refused release


def test_a_first_release_with_scores_measures_every_agent(
        store: LocalBlobs, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[int] = []
    monkeypatch.setattr(release_gate, "ask", lambda questions, _: asked.append(1) or {"q": []})
    put_release(store, NEW, release_record.build_record())
    assert run_gate(store) == 0
    assert len(asked) == len(agents_with_questions(release_record.build_record()["agents"]))


def test_a_kept_score_is_held_against_todays_pass_mark(store: LocalBlobs) -> None:
    record = release_record.build_record()
    put_release(store, NEW, record)
    put_release(store, LAST, record)
    put_scores(store, LAST, **{**dict.fromkeys(record["agents"], 1.0), "report": 0.5})
    assert run_gate(store) == 1


# --- what is let through or refused without a question ------------------------------------------------

def test_a_release_older_than_the_gate_passes_for_a_rollback(store: LocalBlobs, capsys: Any) -> None:
    put_release(store, NEW, {})
    assert run_gate(store) == 0
    assert "SKIPPED" in capsys.readouterr().out and store.get("releases/abc1234/scores.json") is None


def test_files_of_another_commit_are_refused(store: LocalBlobs, capsys: Any) -> None:
    record = release_record.build_record()
    put_release(store, NEW, {**record, "specs": "000000000000"})
    assert run_gate(store) == 1
    assert "check out its commit first" in capsys.readouterr().out


def test_an_unknown_release_and_an_agent_without_questions_are_refused(
        store: LocalBlobs, tmp_path: Path, capsys: Any) -> None:
    assert run_gate(store) == 1 and "no release.json" in capsys.readouterr().out
    with pytest.raises(GateError, match="no gate questions"):
        load_gate("report", tmp_path)


# --- what is kept -------------------------------------------------------------------------------------

def test_the_history_is_newest_first_and_reaches_prod(store: LocalBlobs, tmp_path: Path) -> None:
    last_with_another_report_prompt(store)
    old = [{"agent": "report", "release": LAST, "score": 1.0, "pass_mark": 1.0,
            "measured_at": "2026-12-22T09:30:00Z"}]
    store.put(SCORE_HISTORY, json.dumps(old).encode(), "application/json")
    prod = LocalBlobs(tmp_path / "prod")
    for _ in range(2):
        assert run_gate(store, "--publish", prod.root.as_uri()) == 0
    assert [row.release for row in Releases(prod).history()] == [NEW, LAST]


def test_an_agent_that_another_eval_measures_is_named_and_not_asked(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    gate_file = tmp_path / "evals" / "gate.json"
    gate_file.parent.mkdir()
    monkeypatch.setattr(prompts, "agent_folder", lambda *_: tmp_path)
    gate_file.write_text('{"about": "a", "measured_by": "eval/improvement_proof.py"}', encoding="utf-8")
    assert agents_with_questions(["improvement"]) == []
    assert "eval/improvement_proof.py measures it" in capsys.readouterr().out
    gate_file.write_text('{"about": "neither"}', encoding="utf-8")
    with pytest.raises(GateError, match="give questions"):
        load_gate("improvement")


# --- the money ----------------------------------------------------------------------------------------

def paid_model(usd: float) -> Any:
    reply = SimpleNamespace(cost_usd=usd, text="ok")
    return SimpleNamespace(name="paid", model="m", complete=lambda **_: reply)


def test_the_purse_stops_a_run_at_its_limit_and_remembers_it() -> None:
    purse = Purse(max_usd=0.02)
    model = purse.pay_for(paid_model(0.01))
    model.complete()
    model.complete()
    with pytest.raises(PurseEmpty, match=r"\$0.0200 spent"):
        model.complete()
    with pytest.raises(PurseEmpty):
        purse.confirm()
    assert not hasattr(model, "pick_tool")


def test_a_reply_that_is_read_back_costs_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from agentic_reporting.core.providers.base import LLMResponse
    monkeypatch.setenv("REPLY_STORE", (tmp_path / "replies").as_uri())
    reply = LLMResponse(text="ok", provider="paid", model="m", input_tokens=1, output_tokens=1,
                        cost_usd=0.01, structured_mode="none")
    model = SimpleNamespace(name="paid", model="m", complete=lambda **_: reply)
    purse = Purse(max_usd=1.0)

    def main() -> int:
        with recorded.metered(purse.pay_for):
            recorded.wrap(model).complete(system="s", messages=[], max_tokens=5)
        return 0
    recorded.run(main)
    recorded.run(main)
    assert purse.spent_usd == 0.01


def test_a_run_out_of_money_writes_no_scores(store: LocalBlobs, monkeypatch: pytest.MonkeyPatch) -> None:
    last_with_another_report_prompt(store)
    purses: list[Purse] = []

    def spend(*_: Any) -> dict[str, list[str]]:
        with pytest.raises(PurseEmpty):                        # as on a thread: nobody sees it
            purses[0].before_call()
        return {"q": []}
    monkeypatch.setattr(release_gate, "Purse", lambda usd: purses.append(Purse(usd)) or purses[0])
    monkeypatch.setattr(release_gate, "ask", spend)
    with pytest.raises(PurseEmpty):
        run_gate(store, "--max-usd", "0")
    assert store.get("releases/abc1234/scores.json") is None


# --- the questions --------------------------------------------------------------------------------------

def test_every_agent_has_gate_questions_and_there_are_about_thirty() -> None:
    agents = agents_with_questions(folder.name for folder in agent_manifest.agent_folders())
    questions = {agent: load_gate(agent).questions for agent in agents}
    assert all(len(asked) >= 3 for asked in questions.values())
    assert 25 <= sum(len(asked) for asked in questions.values()) <= 45
    assert {question.eval for asked in questions.values() for question in asked} <= set(gate_questions.ASKERS)


@pytest.mark.parametrize("agent", ["sales_chat", "investigation", "report", "action"])
def test_the_offline_models_answer_every_gate_question(agent: str) -> None:
    """The demand agent's questions need a pipeline run (50 s): CI asks them with --fake."""
    if not (prompts.ROOT / "samples" / "adventureworks.sqlite").is_file():
        pytest.skip("needs samples/adventureworks.sqlite (python samples/load_adventureworks.py)")
    problems = gate_questions.ask(load_gate(agent).questions, Bench(fake=True))
    assert {case: found for case, found in problems.items() if found} == {}
