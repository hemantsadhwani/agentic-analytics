"""agent.yaml: every field is checked, and prompts and manifests must name each other."""

from __future__ import annotations

import re
import shutil
from typing import get_args

import pytest
import yaml

from agentic_reporting.agents.investigation import limits
from agentic_reporting.core import agent_manifest, prompts
from agentic_reporting.core.agent_manifest import ManifestError

TEMPLATE = prompts.ROOT / "docs" / "guide" / "agent_yaml_template.yaml"
WEB_TF = prompts.ROOT / "infra" / "modules" / "app" / "web.tf"
ADR = next((prompts.ROOT / "docs" / "adr").glob("0045-*.md"))


def action_card() -> dict:
    """The fields of a correct agent.yaml, as a test may change them."""
    return {
        "name": "action",
        "job": "Write a ticket from the facts of one case.",
        "owner": "The sales control tower team",
        "pattern": ["prompt chain", "evaluator and repair"],
        "models": [{"id": "google.gemma-3-12b-it", "used_for": "the ticket's words"}],
        "prompts": ["ticket"],
        "tools": [{"name": "open_ticket", "access": "write"}],
        "limits": {"steps": 6, "cost_usd": 0.01, "seconds": 30},
        "eval": {"set": "agentic_reporting/agents/action/evals/cases.json", "pass_mark": 0.9},
        "talks_to": [{"who": "tickets", "how": "mcp"}],
    }


def write_agent(root, card: dict, prompt_names=("ticket",)):
    """The folder of one agent: its agent.yaml and its prompt files."""
    folder = root / "agentic_reporting" / "agents" / "action"
    (folder / "prompts").mkdir(parents=True, exist_ok=True)
    (folder / "agent.yaml").write_text(yaml.safe_dump(card), encoding="utf-8")
    for name in prompt_names:
        (folder / "prompts" / f"{name}.md").write_text("Write a title.\n", encoding="utf-8")
    return folder


def test_a_correct_manifest_loads(tmp_path):
    manifest = agent_manifest.load_manifest(write_agent(tmp_path, action_card()))
    assert manifest.name == "action"
    assert manifest.tools[0].access == "write"
    assert manifest.limits.cost_usd == 0.01
    assert manifest.talks_to[0].how == "mcp"


def test_a_manifest_shows_a_dollar_limit_only_where_code_keeps_one():
    shown = {card.name: card.limits.cost_usd for card in agent_manifest.all_manifests()}
    report = re.search(r'REPORT_MAX_USD\s+= "([\d.]+)"', WEB_TF.read_text(encoding="utf-8")).group(1)
    kept = {"investigation": limits.caps().usd, "report": float(report)}
    assert shown == {**dict.fromkeys(shown, "none"), **kept}


BAD_FIELDS = [
    ("name", "ticket_writer"),                                   # not the folder's name
    ("job", ""),
    ("job", "Write a ticket. Then send it."),                    # two sentences
    ("owner", ""),
    ("pattern", []),
    ("pattern", ["swarm"]),
    ("models", []),
    ("models", [{"id": "google.gemma-3-12b-it"}]),
    ("prompts", []),
    ("prompts", ["ticket", "ticket"]),
    ("tools", [{"name": "open_ticket", "access": "admin"}]),
    ("limits", {"steps": 0, "cost_usd": 0.01, "seconds": 30}),
    ("limits", {"steps": 6, "cost_usd": -1, "seconds": 30}),
    ("limits", {"steps": 6, "cost_usd": "about a cent", "seconds": 30}),
    ("limits", {"steps": 6, "cost_usd": 0.01}),
    ("limits", {"steps": "6", "cost_usd": 0.01, "seconds": 30}),
    ("eval", {"set": "cases.json", "pass_mark": 90}),
    ("eval", {"set": "", "pass_mark": 0.9}),
    ("talks_to", [{"who": "tickets", "how": "email"}]),
    ("skills", ["ticket-writing", "ticket-writing"]),
    ("skills", ["../specs"]),
    ("skills", "ticket-writing"),
    ("colour", "blue"),                                          # a field nobody defined
]


@pytest.mark.parametrize(("field", "value"), BAD_FIELDS)
def test_a_bad_field_is_refused_by_name(tmp_path, field, value):
    folder = write_agent(tmp_path, {**action_card(), field: value})
    with pytest.raises(ManifestError, match=field):
        agent_manifest.load_manifest(folder)


@pytest.mark.parametrize("field", sorted(action_card()))
def test_a_field_left_out_is_refused_by_name(tmp_path, field):
    card = action_card()
    del card[field]
    with pytest.raises(ManifestError, match=field):
        agent_manifest.load_manifest(write_agent(tmp_path, card))


@pytest.mark.parametrize("text", ["- a list\n", "name: [unclosed\n", ""])
def test_a_file_that_is_not_a_mapping_is_refused(tmp_path, text):
    folder = write_agent(tmp_path, action_card())
    (folder / "agent.yaml").write_text(text, encoding="utf-8")
    with pytest.raises(ManifestError, match=r"agent\.yaml"):
        agent_manifest.load_manifest(folder)


def test_all_manifests_finds_the_agents_and_the_one_deployed_apart(tmp_path):
    write_agent(tmp_path, action_card())
    demand = tmp_path / "demand_agent"
    demand.mkdir()
    (demand / "agent.yaml").write_text(yaml.safe_dump({**action_card(), "name": "demand_agent"}), "utf-8")
    assert [m.name for m in agent_manifest.all_manifests(tmp_path)] == ["action", "demand_agent"]


def test_prompts_and_manifest_that_match_have_no_problems(tmp_path):
    write_agent(tmp_path, action_card())
    assert agent_manifest.manifest_problems(tmp_path) == []


def test_a_prompt_the_manifest_names_but_nobody_wrote_is_a_problem(tmp_path):
    write_agent(tmp_path, {**action_card(), "prompts": ["ticket", "summary"]})
    assert agent_manifest.manifest_problems(tmp_path) == [
        "action: agent.yaml names the prompt summary, but prompts/summary.md is missing"]


def test_a_prompt_file_no_manifest_names_is_a_problem(tmp_path):
    write_agent(tmp_path, action_card(), prompt_names=("ticket", "old_ticket"))
    assert agent_manifest.manifest_problems(tmp_path) == [
        "action: prompts/old_ticket.md is not named in agent.yaml"]


def test_an_agent_whose_prompts_lie_in_a_skill_names_none_of_its_own(tmp_path):
    folder = write_agent(tmp_path, {**action_card(), "prompts": [], "skills": ["ticket-writing"]}, ())
    (tmp_path / "skills" / "ticket-writing").mkdir(parents=True)
    assert agent_manifest.load_manifest(folder).prompts == []
    assert agent_manifest.manifest_problems(tmp_path) == []


def test_a_folder_with_neither_a_manifest_nor_prompts_is_not_an_agent_yet(tmp_path):
    (tmp_path / "agentic_reporting" / "agents" / "improvement").mkdir(parents=True)
    assert agent_manifest.agent_folders(tmp_path) == []


def test_every_agent_of_this_repo_matches_its_files():
    assert agent_manifest.manifest_problems() == []
    names = {manifest.name for manifest in agent_manifest.all_manifests()}
    assert {"sales_chat", "report", "investigation", "demand_agent"} <= names


def test_an_agent_folder_without_a_manifest_is_a_problem(tmp_path):
    (write_agent(tmp_path, action_card()) / "agent.yaml").unlink()
    assert agent_manifest.manifest_problems(tmp_path) == ["action: agent.yaml is missing"]


def test_skills_may_be_left_out(tmp_path):
    assert agent_manifest.load_manifest(write_agent(tmp_path, action_card())).skills == []


def test_a_skill_that_has_a_folder_is_no_problem(tmp_path):
    write_agent(tmp_path, {**action_card(), "skills": ["ticket-writing"]})
    (tmp_path / "skills" / "ticket-writing").mkdir(parents=True)
    assert agent_manifest.manifest_problems(tmp_path) == []


def test_a_skill_without_a_folder_is_a_problem(tmp_path):
    write_agent(tmp_path, {**action_card(), "skills": ["ticket-writing"]})
    assert agent_manifest.manifest_problems(tmp_path) == [
        "action: agent.yaml names the skill ticket-writing, but skills/ticket-writing/ is missing"]


def test_the_patterns_are_the_words_of_the_decision_page():
    page = ADR.read_text(encoding="utf-8").lower()
    for pattern in get_args(agent_manifest.Pattern):
        assert pattern.lower() in page


def test_the_template_is_a_correct_manifest_with_a_comment_for_every_field(tmp_path):
    folder = tmp_path / yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))["name"]
    folder.mkdir()
    shutil.copy(TEMPLATE, folder / "agent.yaml")
    manifest = agent_manifest.load_manifest(folder)
    lines = TEMPLATE.read_text(encoding="utf-8").splitlines()
    for field in type(manifest).model_fields:
        at = next(n for n, line in enumerate(lines) if re.match(rf"{field}:", line))
        assert lines[at - 1].startswith("# "), f"{field} has no comment line above it"
