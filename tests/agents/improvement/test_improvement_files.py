"""The path rule: the team changes prompt files and spec files, and nothing else."""

from __future__ import annotations

import io
import os
from pathlib import Path

import pytest
from improvement_helpers import ROOT, WRITER

from agentic_reporting.agents.improvement.__main__ import main, refused_files
from agentic_reporting.agents.improvement.files import Desk, PathRefused, check_path, content_problems


@pytest.mark.parametrize("path", [
    WRITER, "agentic_reporting/agents/sales_chat/prompts/answer.md", "demand_agent/prompts/note.md",
    "skills/monthly-business-review/prompts/style.md", "specs/metrics.yaml"])
def test_prompts_and_specs_are_allowed(path: str) -> None:
    assert check_path(path) == path


@pytest.mark.parametrize("path", [
    "agentic_reporting/core/check.py",
    "agentic_reporting/agents/sales_chat/agent.yaml",
    "agentic_reporting/agents/sales_chat/prompts/answer.py",
    "agentic_reporting/agents/sales_chat/prompts/deeper/answer.md",
    ".github/workflows/deploy.yml",
    "infra/modules/app/api.tf",
    "skills/investigate-a-change/rules.yaml",
    "eval/datasets/improvement/hidden/report/cases.yaml",
    "specs/../agentic_reporting/core/check.py",
    "specs/../specs/metrics.yaml",
    "../specs/metrics.yaml",
    "/specs/metrics.yaml",
    "C:/specs/metrics.yaml",
    "specs\\metrics.yaml",
    "specs/metrics.yaml\n",
    "./specs/metrics.yaml",
    "specs//metrics.yaml",
    ""])
def test_every_other_path_is_refused(path: str) -> None:
    with pytest.raises(PathRefused):
        check_path(path)


@pytest.mark.parametrize("path", [
    "agentic_reporting/agents/improvement/prompts/write_fix.md",
    "agentic_reporting/agents/sales_chat/prompts/read_request.md",
    "agentic_reporting/agents/sales_chat/prompts/screen_task.md",
    "specs/documents.yaml",
    "specs/sales_tables.yaml"])
def test_a_locked_file_is_refused_with_its_reason(path: str) -> None:
    with pytest.raises(PathRefused, match="is locked: "):
        check_path(path)


def test_a_link_to_another_place_is_refused(tmp_path: Path) -> None:
    secret = tmp_path / "secret.yaml"
    secret.write_text("a: 1", encoding="utf-8")
    root = tmp_path / "repo"
    (root / "specs").mkdir(parents=True)
    try:
        os.symlink(secret, root / "specs" / "metrics.yaml")
    except OSError:
        pytest.skip("this computer does not let us make a link")
    with pytest.raises(PathRefused, match="link"):
        Desk(root).read("specs/metrics.yaml")
    with pytest.raises(PathRefused, match="link"):
        Desk(root).write("specs/metrics.yaml", "b: 2")
    assert secret.read_text(encoding="utf-8") == "a: 1"


def test_a_linked_folder_is_refused_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The same rule without a real link, for a computer that cannot make one."""
    (tmp_path / "specs").mkdir()
    (tmp_path / "specs" / "metrics.yaml").write_text("a: 1", encoding="utf-8")
    desk = Desk(tmp_path)
    monkeypatch.setattr(Path, "resolve", lambda self, strict=False: Path("/somewhere/else"))
    with pytest.raises(PathRefused, match="link"):
        desk.read("specs/metrics.yaml")


def test_the_team_makes_no_new_prompt(tmp_path: Path) -> None:
    with pytest.raises(PathRefused, match="does not exist"):
        Desk(tmp_path).write("specs/new_words.yaml", "a: 1")


def test_each_agent_has_its_prompts_and_its_specs() -> None:
    desk = Desk()
    assert {WRITER, "specs/investigate.yaml"} <= set(desk.of_agent("investigation"))
    assert desk.of_agent("demand_agent") == ["demand_agent/prompts/note.md"]
    assert desk.of_agent("improvement") == []
    assert desk.users_of("specs/metrics.yaml") == ["investigation", "report", "sales_chat"]


def test_a_change_keeps_the_places_that_code_fills() -> None:
    assert content_problems(WRITER, "At most {max_words} words.", "At most {max_words} plain words.") == []
    assert "max_words" in content_problems(WRITER, "At most {max_words} words.", "At most 60 words.")[0]
    assert content_problems(WRITER, "x", "  \n") == ["the file would be empty"]


def test_a_spec_stays_yaml_with_the_same_parts() -> None:
    old = (ROOT / "specs" / "metrics.yaml").read_text(encoding="utf-8")
    assert content_problems("specs/metrics.yaml", old, old.replace("Net revenue", "Net sales")) == []
    assert content_problems("specs/metrics.yaml", old, "metrics: [")
    assert content_problems("specs/metrics.yaml", old, "metrics: []")


def test_a_pull_request_with_any_other_file_is_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    good = [WRITER, "eval/datasets/improvement/known/report/found-d-0123456789ab.yaml",
            "agentic_reporting/agents/improvement/results.json", "agentic_reporting/release_record.json"]
    assert refused_files(good) == []
    bad = ["eval/datasets/improvement/known/report/cases.yaml",
           "eval/datasets/improvement/hidden/report/cases.yaml",
           ".github/workflows/improve.yml", "agentic_reporting/core/check.py"]
    assert refused_files([*good, *bad]) == bad
    monkeypatch.setattr("sys.stdin", io.StringIO("\n".join([*good, bad[0]]) + "\n"))
    assert main(["check-files"]) == 1
