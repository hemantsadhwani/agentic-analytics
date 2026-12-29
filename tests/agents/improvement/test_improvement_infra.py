"""The state machine, the rights and the workflow of the improvement team (ADR-0058). The AWS resources
are checked by ``infra/modules/app/tests/improvement.tftest.hcl``."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from agentic_reporting.agents.improvement import ask, handler
from eval.state_machine import StateMachine, definition

ROOT = Path(__file__).resolve().parents[3]
APP = ROOT / "infra" / "modules" / "app"
DEFINITION = APP / "improvement.asl.json.tftpl"
TF = (APP / "improvement.tf").read_text(encoding="utf-8")
WORKFLOW = (ROOT / ".github" / "workflows" / "improve.yml").read_text(encoding="utf-8")


def ran(answers: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]], str]:
    """The states, the calls and the end of one run in which each step gives its answer."""
    calls: list[dict[str, Any]] = []

    def invoke(payload: dict[str, Any]) -> dict[str, Any]:
        calls.append(payload)
        answer = answers[payload["step"]]
        if isinstance(answer, Exception):
            raise answer
        return {"run": payload["run"], **answer}

    spec = definition(DEFINITION, function_arn="fn", step_seconds=630, run_seconds=3600)
    machine = StateMachine(spec, invoke)
    machine.start_execution(stateMachineArn="arn", name="one", input='{"run": "run-1"}')
    done = machine.run("one")
    return done.path, calls, done.status


# --- the state machine --------------------------------------------------------------------------

def test_a_run_collects_and_then_diagnoses() -> None:
    path, calls, status = ran({"collect": {"go": "diagnose", "groups": 2}, "diagnose": {"diagnoses": 2}})
    assert (path, status) == (["Collect", "Collected", "Diagnose", "Done"], "SUCCEEDED")
    assert calls == [{"step": "collect", "run": "run-1"}, {"step": "diagnose", "run": "run-1"}]


def test_a_week_without_failures_ends_early() -> None:
    path, _, status = ran({"collect": {"go": "stop", "groups": 0}})
    assert (path, status) == (["Collect", "Collected", "Done"], "SUCCEEDED")


def test_a_step_that_fails_twice_fails_the_run() -> None:
    _, calls, status = ran({"collect": {"go": "diagnose"}, "diagnose": RuntimeError("no model")})
    assert status == "FAILED" and [one["step"] for one in calls] == ["collect", "diagnose", "diagnose"]


def test_terraform_fills_every_place_of_the_definition() -> None:
    places = set(re.findall(r"\$\{(\w+)\}", DEFINITION.read_text(encoding="utf-8")))
    call = TF.split("templatefile(", 1)[1].split("})", 1)[0]
    assert set(re.findall(r"(?m)^    (\w+) +=", call)) == places


@pytest.mark.parametrize("run", ["../other", "a/b", "", "x" * 65, "run 1"])
def test_a_run_id_cannot_leave_its_folder(run: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IMPROVEMENT_STORE", tmp_path.as_uri())
    with pytest.raises(ValueError, match="run id"):
        handler.handler({"step": "collect", "run": run})
    assert list(tmp_path.iterdir()) == []


# --- the rights ---------------------------------------------------------------------------------

def test_the_boundary_allows_every_right_the_team_asks_for() -> None:
    boundary = json.loads(re.sub(r"\$\{\w+\}", "x", (ROOT / "infra" / "bootstrap" / "boundary.json.tftpl")
                                 .read_text(encoding="utf-8")))
    allowed = {action for statement in boundary["Statement"] for action in (
        [statement["Action"]] if isinstance(statement["Action"], str) else statement["Action"])}
    wanted = set(re.findall(r'"((?:states|dynamodb|s3|lambda|logs|bedrock):[A-Z]\w+)"', TF))
    assert {"states:StartExecution", "dynamodb:Query", "bedrock:InvokeModel"} <= wanted
    assert {one for one in wanted - allowed if not one.startswith("dynamodb:")} == set()
    assert "dynamodb:*" in allowed


def test_terraform_grants_the_two_models_the_code_calls() -> None:
    assert set(re.findall(r"foundation-model/([\w.-]+)", TF)) == {ask.GEMMA, ask.DEEPSEEK}


def test_it_is_on_in_dev_and_off_in_prod() -> None:
    def default(env: str) -> str:
        text = (ROOT / "infra" / "envs" / env / "variables.tf").read_text(encoding="utf-8")
        return re.search(r'variable "improvement_enabled" \{.*?default += (\w+)', text, re.S).group(1)
    assert (default("dev"), default("prod")) == ("true", "false")


# --- the workflow -------------------------------------------------------------------------------

def jobs() -> dict[str, Any]:
    return yaml.safe_load(WORKFLOW)["jobs"]


def scripts(job: str) -> str:
    return "\n".join(step.get("run", "") for step in jobs()[job]["steps"])


def test_a_person_starts_the_workflow_and_nothing_else_does() -> None:
    assert list(yaml.safe_load(WORKFLOW)[True]) == ["workflow_dispatch"]        # YAML reads `on` as true


def test_no_job_has_both_the_aws_login_and_the_right_to_write() -> None:
    assert yaml.safe_load(WORKFLOW)["permissions"] == {}
    assert jobs()["repair"]["permissions"] == {"contents": "read", "id-token": "write"}
    assert jobs()["pull-request"]["permissions"] == {"contents": "write", "pull-requests": "write"}
    assert "aws" not in scripts("pull-request")


def test_the_workflow_reads_diagnoses_only() -> None:
    assert re.findall(r"s3://\S+", scripts("repair")) == [
        's3://aref-dev-artifacts-$account/improvement/diagnoses/$RUN/"']


def test_the_input_never_becomes_part_of_a_script() -> None:
    assert "${{" not in scripts("repair") + scripts("pull-request")
    assert "[A-Za-z0-9-]{1,64}" in scripts("repair") and handler.RUN.pattern == "[A-Za-z0-9-]{1,64}"


def test_the_files_are_checked_before_the_patch_reaches_the_working_tree() -> None:
    text = scripts("pull-request")
    assert text.index("git apply --cached") < text.index("check-files") < text.index("git push")
    assert "gh pr merge" not in text and "secrets." not in WORKFLOW
