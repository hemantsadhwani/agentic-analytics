"""The release record: what each agent runs with, and a check that fails when it is out of date."""

from __future__ import annotations

import json

import pytest
import yaml

from agentic_reporting.core import prompts, release_record

CARD = {
    "name": "action",
    "job": "Write a ticket from the facts of one case.",
    "owner": "The sales control tower team",
    "pattern": ["prompt chain"],
    "models": [{"id": "google.gemma-3-12b-it", "used_for": "the ticket's words"}],
    "prompts": ["ticket"],
    "tools": [],
    "limits": {"steps": 6, "cost_usd": 0.01, "seconds": 30},
    "eval": {"set": "evals/cases.json", "pass_mark": 0.9},
    "talks_to": [],
    "skills": ["ticket-writing"],
}


@pytest.fixture
def repo(tmp_path):
    """A small repo with one agent, one prompt, one skill and one spec file, and its record written."""
    folder = prompts.agent_folder("action", tmp_path)
    (folder / "prompts").mkdir(parents=True)
    (folder / "agent.yaml").write_text(yaml.safe_dump(CARD), encoding="utf-8")
    (folder / "prompts" / "ticket.md").write_text("Write a title.\n", encoding="utf-8")
    (tmp_path / "specs" / "notes").mkdir(parents=True)
    (tmp_path / "specs" / "metrics.yaml").write_text("sales: net\n", encoding="utf-8")
    skill = tmp_path / "skills" / "ticket-writing" / "prompts"
    skill.mkdir(parents=True)
    (skill / "style.md").write_text("Write short sentences.\n", encoding="utf-8")
    release_record.write_record(tmp_path)
    return tmp_path


def ticket_prompt(repo):
    return prompts.agent_folder("action", repo) / "prompts" / "ticket.md"


def test_the_record_holds_prompts_models_skills_and_the_specs_hash(repo):
    kept = json.loads((repo / release_record.RECORD).read_text(encoding="utf-8"))
    ticket = prompts.read_prompt(prompts.agent_folder("action", repo), "ticket")
    skill_hash = kept["agents"]["action"]["skills"]["ticket-writing"]
    assert kept["agents"] == {"action": {"prompts": {"ticket": ticket.hash},
                                         "models": ["google.gemma-3-12b-it"],
                                         "skills": {"ticket-writing": skill_hash}}}
    assert len(skill_hash) == len(kept["specs"]) == prompts.HASH_LENGTH


def test_an_unchanged_tree_passes_the_check(repo):
    assert release_record.differences(repo) == []
    release_record.main(["--check"], root=repo)


def test_a_changed_prompt_fails_the_check_and_is_named(repo):
    ticket_prompt(repo).write_text("Write a long title.\n", encoding="utf-8")
    assert release_record.differences(repo) == ["agent action"]
    with pytest.raises(SystemExit, match="agent action"):
        release_record.main(["--check"], root=repo)


def test_writing_the_record_again_makes_the_check_pass(repo):
    ticket_prompt(repo).write_text("Write a long title.\n", encoding="utf-8")
    release_record.main([], root=repo)
    assert release_record.differences(repo) == []


def test_line_endings_alone_do_not_fail_the_check(repo):
    ticket_prompt(repo).write_bytes(b"Write a title.\r\n")
    (repo / "specs" / "metrics.yaml").write_bytes(b"sales: net\r\n")
    style = repo / "skills" / "ticket-writing" / "prompts" / "style.md"
    style.write_bytes(b"Write short sentences.\r\n")
    assert release_record.differences(repo) == []


@pytest.mark.parametrize("change", ["changed", "added", "renamed"])
def test_a_change_in_the_specs_fails_the_check(repo, change):
    metrics = repo / "specs" / "metrics.yaml"
    if change == "changed":
        metrics.write_text("sales: gross\n", encoding="utf-8")
    elif change == "added":
        (repo / "specs" / "notes" / "new.md").write_text("A note.\n", encoding="utf-8")
    else:
        metrics.rename(repo / "specs" / "measures.yaml")
    assert release_record.differences(repo) == ["specs"]


def test_a_record_that_was_never_written_fails_the_check(repo):
    (repo / release_record.RECORD).unlink()
    assert release_record.differences(repo) == ["the whole record: it is not written yet"]


def test_a_new_agent_fails_the_check(repo):
    other = prompts.agent_folder("report", repo)
    (other / "prompts").mkdir(parents=True)
    (other / "agent.yaml").write_text(yaml.safe_dump({**CARD, "name": "report"}), encoding="utf-8")
    (other / "prompts" / "ticket.md").write_text("Write a title.\n", encoding="utf-8")
    assert release_record.differences(repo) == ["agent report"]


@pytest.mark.parametrize("change", ["changed", "added"])
def test_a_change_in_a_skill_changes_the_agent_that_runs_it(repo, change):
    prompts_of_skill = repo / "skills" / "ticket-writing" / "prompts"
    name = "style.md" if change == "changed" else "tone.md"
    (prompts_of_skill / name).write_text("Write long sentences.\n", encoding="utf-8")
    assert release_record.differences(repo) == ["agent action"]


def test_a_change_in_a_skill_nobody_runs_changes_nothing(repo):
    (repo / "skills" / "other").mkdir()
    (repo / "skills" / "other" / "SKILL.md").write_text("Other.\n", encoding="utf-8")
    assert release_record.differences(repo) == []


SCORES = {"action": 0.93, "report": 0.97}


def record(**changes) -> dict:
    """The record of a release with two agents; ``changes`` replace parts of the action agent."""
    action = {"prompts": {"ticket": "aaa"}, "models": ["gemma"], "skills": {"ticket-writing": "bbb"}}
    report = {"prompts": {"section": "ccc"}, "models": ["gemma"], "skills": {}}
    return {"agents": {"action": {**action, **changes}, "report": report}, "specs": "ddd"}


def test_nothing_is_measured_again_when_nothing_changed():
    assert release_record.agents_to_measure(record(), record(), SCORES) == []


@pytest.mark.parametrize("change", [
    {"prompts": {"ticket": "changed"}},
    {"prompts": {"ticket": "aaa", "summary": "new"}},
    {"models": ["deepseek"]},
    {"skills": {"ticket-writing": "changed"}},
])
def test_only_the_agent_that_changed_is_measured_again(change):
    assert release_record.agents_to_measure(record(**change), record(), SCORES) == ["action"]


def test_a_change_in_the_specs_measures_every_agent_again():
    promoting = {**record(), "specs": "changed"}
    assert release_record.agents_to_measure(promoting, record(), SCORES) == ["action", "report"]


def test_an_agent_without_a_score_is_measured():
    assert release_record.agents_to_measure(record(), record(), {"action": 0.93}) == ["report"]


@pytest.mark.parametrize("last", [None, {"release": "release-abc1234", "commit": "abc1234"}])
def test_every_agent_is_measured_when_the_last_release_has_no_record(last):
    assert release_record.agents_to_measure(record(), last, SCORES) == ["action", "report"]


def test_a_new_agent_is_measured_and_a_removed_one_is_not():
    last = record()
    last["agents"]["old_agent"] = last["agents"].pop("report")
    assert release_record.agents_to_measure(record(), last, SCORES) == ["report"]


def test_no_record_is_written_while_a_prompt_has_no_manifest_line(repo):
    ticket_prompt(repo).with_name("old.md").write_text("Old words.\n", encoding="utf-8")
    with pytest.raises(SystemExit, match=r"old\.md is not named"):
        release_record.main([], root=repo)


def test_a_folder_without_agents_is_refused(tmp_path):
    (tmp_path / "specs").mkdir()
    with pytest.raises(release_record.RecordError, match="no agent"):
        release_record.build_record(tmp_path)


def test_the_running_release_comes_from_the_deploy(monkeypatch):
    monkeypatch.setenv("AR_RELEASE", "release-abc1234")
    assert release_record.current_release() == "release-abc1234"


@pytest.mark.parametrize("value", [None, "", " "])
def test_without_a_deploy_the_release_is_local(monkeypatch, value):
    monkeypatch.delenv("AR_RELEASE", raising=False)
    if value is not None:
        monkeypatch.setenv("AR_RELEASE", value)
    assert release_record.current_release() == "local"
