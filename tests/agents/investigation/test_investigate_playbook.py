"""The playbook skill (skills/investigate-a-change): it loads, it is validated, its standard
plan is valid, and code reads its rules (a changed cause-word list changes the checker)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from agentic_reporting.agents.investigation import checker, limits, playbook
from agentic_reporting.agents.investigation.playbook import PLAYBOOK, PlaybookError, load_from


def copy(tmp_path: Path) -> Path:
    return Path(shutil.copytree(PLAYBOOK, tmp_path / PLAYBOOK.name))


def edit_yaml(path: Path, fn) -> None:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    fn(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_the_shipped_playbook_loads_with_every_part() -> None:
    pb = playbook.load()
    assert [a.name for a in pb.agents.agents] == ["sales", "forecast", "documents",
                                                  "relationships"]
    assert set(pb.prompts) == set(playbook.PROMPTS)
    assert pb.rules.caps.model_calls == 16 and pb.rules.caps.usd == 0.02
    assert pb.rules.caps.hard_stop_seconds == 75
    assert "because" in pb.rules.cause_words


def test_the_standard_plan_is_valid() -> None:
    pb = playbook.load()
    agents = [t.agent for t in pb.agents.standard_plan]
    assert agents[0] == "sales" and len(agents) <= pb.rules.caps.tasks_per_round
    for agent in set(agents):
        assert agents.count(agent) <= pb.rules.per_agent[agent]
    from agentic_reporting.agents.investigation.dims import catalogue
    assert set(pb.agents.standard_cuts) <= {d.name for d in catalogue()}
    assert all(t.agent != "forecast" for t in pb.agents.standard_follow_up)


def test_prompts_fill_their_placeholders_and_refuse_a_missing_one() -> None:
    pb = playbook.load()
    text = pb.prompt("writer", max_sentences=3, cause_words='"because"')
    assert "{" not in text and '"because"' in text
    with pytest.raises(PlaybookError):
        pb.prompt("writer", max_sentences=3)


def test_a_changed_cause_word_list_changes_the_checker(tmp_path: Path) -> None:
    p = copy(tmp_path)
    text = "Reseller sales surged at the same time as the Touring promotions."
    assert checker.cause_problems(text, playbook.load().rules.cause_words) == []
    edit_yaml(p / "rules.yaml", lambda d: d["cause_words"].append("surged"))
    got = checker.cause_problems(text, load_from(p).rules.cause_words)
    assert len(got) == 1 and "surged" in got[0]


@pytest.mark.parametrize(("what", "change"), [
    ("an unknown agent label", lambda p: edit_yaml(
        p / "agents.yaml", lambda d: d["agents"][0].update(label="Analyst"))),
    ("a cut not in the catalogue", lambda p: edit_yaml(
        p / "agents.yaml", lambda d: d["standard_cuts"].append("weather"))),
    ("round 1's minimum that is not a sales task", lambda p: edit_yaml(
        p / "agents.yaml", lambda d: d.update(round1_minimum={
            "agent": "forecast", "ask": "Was it expected?"}))),
    ("a standard plan without sales", lambda p: edit_yaml(
        p / "agents.yaml", lambda d: d.update(standard_plan=[
            {"agent": "documents", "ask": "What was recorded?"}]))),
    ("a link word that states a cause", lambda p: edit_yaml(
        p / "rules.yaml", lambda d: d["link_words"].append("because of"))),
    ("caps out of order", lambda p: edit_yaml(
        p / "rules.yaml", lambda d: d["caps"].update(writer_start_seconds=90))),
    ("an unknown key", lambda p: edit_yaml(p / "rules.yaml", lambda d: d.update(colour="red"))),
    ("a missing prompt", lambda p: (p / "prompts" / "writer.md").unlink()),
    ("an unused prompt", lambda p: (p / "prompts" / "extra.md").write_text("x", "utf-8")),
    ("a report card", lambda p: (p / "SKILL.md").write_text(
        (p / "SKILL.md").read_text("utf-8").replace("kind: playbook", "kind: report"),
        "utf-8")),
])
def test_a_malformed_playbook_fails_loudly_at_load(tmp_path: Path, what: str, change) -> None:
    p = copy(tmp_path)
    change(p)
    with pytest.raises(PlaybookError):
        load_from(p)


def test_caps_take_environment_overrides(monkeypatch) -> None:
    monkeypatch.setenv("INVESTIGATE_MAX_CALLS", "3")
    monkeypatch.setenv("INVESTIGATE_MAX_USD", "0.5")
    c = limits.caps()
    assert (c.model_calls, c.usd, c.tasks_per_round) == (3, 0.5, 6)
    monkeypatch.setenv("INVESTIGATE_WRITER_START_SECONDS", "99")
    with pytest.raises(ValueError):          # still validated: the writer must start before the stop
        limits.caps()
