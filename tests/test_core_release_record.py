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
}


@pytest.fixture
def repo(tmp_path):
    """A small repo with one agent, one prompt and one spec file, and its record written."""
    folder = prompts.agent_folder("action", tmp_path)
    (folder / "prompts").mkdir(parents=True)
    (folder / "agent.yaml").write_text(yaml.safe_dump(CARD), encoding="utf-8")
    (folder / "prompts" / "ticket.md").write_text("Write a title.\n", encoding="utf-8")
    (tmp_path / "specs" / "notes").mkdir(parents=True)
    (tmp_path / "specs" / "metrics.yaml").write_text("sales: net\n", encoding="utf-8")
    release_record.write_record(tmp_path)
    return tmp_path


def ticket_prompt(repo):
    return prompts.agent_folder("action", repo) / "prompts" / "ticket.md"


def write_score(repo, prompt_hash: str) -> None:
    """The file the release gate leaves after it tested the agent."""
    folder = prompts.agent_folder("action", repo) / "evals"
    folder.mkdir()
    score = {"score": 0.93, "measured_on": "2026-12-29", "prompts": {"ticket": prompt_hash},
             "models": ["google.gemma-3-12b-it"]}
    (folder / "score.json").write_text(json.dumps(score), encoding="utf-8")


def test_the_record_holds_prompts_models_and_the_specs_hash(repo):
    record = json.loads((repo / release_record.RECORD).read_text(encoding="utf-8"))
    ticket = prompts.read_prompt(prompts.agent_folder("action", repo), "ticket")
    assert record["agents"]["action"]["prompts"] == {"ticket": ticket.hash}
    assert record["agents"]["action"]["models"] == ["google.gemma-3-12b-it"]
    assert record["agents"]["action"]["eval"] == {"set": "evals/cases.json", "pass_mark": 0.9, "score": None,
                                                  "measured_on": None, "score_is_current": False}
    assert len(record["specs"]) == prompts.HASH_LENGTH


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


def test_a_score_counts_for_the_prompts_it_was_measured_with(repo):
    write_score(repo, prompts.read_prompt(prompts.agent_folder("action", repo), "ticket").hash)
    measured = release_record.build_record(repo)["agents"]["action"]["eval"]
    assert (measured["score"], measured["measured_on"]) == (0.93, "2026-12-29")
    assert measured["score_is_current"] is True


def test_a_score_from_before_a_prompt_change_is_marked_as_old(repo):
    write_score(repo, prompt_hash="0123456789ab")
    measured = release_record.build_record(repo)["agents"]["action"]["eval"]
    assert measured["score"] == 0.93
    assert measured["score_is_current"] is False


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
