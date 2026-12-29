"""Terraform and the code agree on the tower (ADR-0053): the definition's places, the routes, the times and
the rights under the boundary. The resources themselves are checked by
``infra/modules/app/tests/tower.tftest.hcl``."""

from __future__ import annotations

import json
import re
from fnmatch import fnmatch
from pathlib import Path

import pytest

pytest.importorskip("a2a")
pytest.importorskip("jwt")

from agentic_reporting.api.routes import tower as routes  # noqa: E402
from agentic_reporting.workflows.tower import review, runs, steps  # noqa: E402
from eval.tower_eval import LIVE_LOOK  # noqa: E402
from eval.tower_world import DEFINITION, machine_definition  # noqa: E402

INFRA = Path(__file__).resolve().parents[3] / "infra"
TF = (INFRA / "modules" / "app" / "tower.tf").read_text(encoding="utf-8")


def test_terraform_fills_every_place_of_the_definition() -> None:
    places = set(re.findall(r"\$\{(\w+)\}", DEFINITION.read_text(encoding="utf-8")))
    call = TF.split("templatefile(", 1)[1].split("})", 1)[0]
    assert set(re.findall(r"(?m)^    (\w+) +=", call)) == places


def test_the_gateway_and_the_service_have_the_same_routes() -> None:
    served = {f"{method} {re.sub('{.*?}', '{id}', route.path)}" for route in routes.router.routes
              for method in route.methods}
    block = TF.split("tower_routes = ", 1)[1].split("])", 1)[0]
    assert set(re.findall(r'"([A-Z]+ /api[^"]+)"', block)) == served


def test_the_machine_knows_every_step_that_a_run_can_ask_for() -> None:
    known = {choice["StringEquals"] for choice in machine_definition()["States"]["Route"]["Choices"]}
    assert known == {"watch", *steps.FIRST_RUN, *steps.SECOND_RUN, steps.END}


def test_the_wait_for_the_demand_agent_fits_into_one_step() -> None:
    step_seconds = int(re.search(r"tower_timeout = (\d+)", TF).group(1))
    assert step_seconds >= review.MOST_LOOKS * review.LOOK_AGAIN_SECONDS + 60


def test_the_rule_sends_a_live_look_as_the_code_reads_it() -> None:
    sent = re.search(r"input +?= jsonencode\((.+?)\) #", TF).group(1)
    assert json.loads(re.sub(r"(\w+) = ", r'"\1": ', sent)) == LIVE_LOOK
    assert runs.MACHINE_VARIABLE in TF


def test_the_boundary_allows_every_right_the_tower_asks_for() -> None:
    """So switching it on needs no new permission."""
    text = (INFRA / "bootstrap" / "boundary.json.tftpl").read_text(encoding="utf-8")
    boundary = json.loads(text.replace("${region}", "ap-south-1").replace("${account_id}", "111122223333"))
    allowed = {action for statement in boundary["Statement"] for action in (
        [statement["Action"]] if isinstance(statement["Action"], str) else statement["Action"])}
    wanted = set(re.findall(r'"((?:states|dynamodb|s3|lambda|logs|bedrock|secretsmanager):\w+)"', TF))
    assert "states:StartExecution" in wanted
    assert not [right for right in wanted if not any(fnmatch(right, pattern) for pattern in allowed)]
    assert "SendTask" not in re.sub(r"(?m)^#.*$", "", TF)               # nobody may continue a paused run
