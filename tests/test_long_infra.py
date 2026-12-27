"""Terraform and the code agree on long investigations (ADR-0049): the definition's places, the
routes, the times, the rights under the boundary, and the script that makes the index. The resources
themselves are checked by ``infra/modules/app/tests/long_investigation.tftest.hcl``."""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from long_helpers import DEFINITION
from test_document_index_script import Account

from agentic_reporting.embeddings import FakeEmbedder
from agentic_reporting.long_investigation import rules

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "infra"))
import document_index  # noqa: E402

TF = (ROOT / "infra" / "modules" / "app" / "long_investigation.tf").read_text(encoding="utf-8")


def number(name: str) -> int:
    found = re.search(rf"(?m)^  {name} += ([0-9 *]+)", TF)
    assert found, name
    product = 1
    for part in found.group(1).split("*"):
        product *= int(part)
    return product


def test_terraform_fills_every_place_of_the_definition() -> None:
    places = set(re.findall(r"\$\{(\w+)\}", DEFINITION.read_text(encoding="utf-8")))
    call = TF.split("templatefile(", 1)[1].split("})", 1)[0]
    assert set(re.findall(r"(?m)^    (\w+) +=", call)) == places


def test_the_gateway_and_the_service_have_the_same_routes() -> None:
    from agentic_reporting.routes import long
    served = {f"{method} {re.sub('{.*?}', '{id}', route.path)}" for route in long.router.routes
              for method in route.methods}
    block = TF.split("long_routes = ", 1)[1].split("])", 1)[0]
    assert set(re.findall(r'"([A-Z]+ /api[^"]+)"', block)) == served


def test_the_times_fit_into_each_other() -> None:
    limits = rules.load()
    assert limits.task_seconds < limits.step_seconds < number("long_timeout")
    assert limits.running_hours * 3600 + 3600 <= number("long_running")
    lifecycle = (ROOT / "infra" / "modules" / "app" / "artifacts.tf").read_text(encoding="utf-8")
    assert f"expiration {{ days = {limits.keep_days} }}" in lifecycle


def test_the_boundary_allows_all_but_the_one_line_the_owner_must_accept() -> None:
    """``states:SendTaskSuccess`` has no resource to name, so it can only be allowed on ``*``. The guard
    in test_deploy_pipeline.py refuses that until a person lists it there. So the line is not in the
    boundary: the runbook holds it, for the owner."""
    text = (ROOT / "infra" / "bootstrap" / "boundary.json.tftpl").read_text(encoding="utf-8")
    text = text.replace("${region}", "ap-south-1").replace("${account_id}", "111122223333")
    boundary = json.loads(text)
    assert len(json.dumps(boundary, separators=(",", ":"))) < 6144            # IAM's limit for one policy
    allowed = {action for statement in boundary["Statement"] for action in (
        [statement["Action"]] if isinstance(statement["Action"], str) else statement["Action"])}
    wanted = set(re.findall(r'"((?:states|cognito-idp|s3vectors|s3|lambda|logs|bedrock):\w+)"', TF))
    assert {"states:SendTaskSuccess", "cognito-idp:AdminGetUser"} <= wanted
    assert wanted - allowed == {"states:SendTaskSuccess"}
    runbook = (ROOT / "docs" / "runbooks" / "long_investigations.md").read_text(encoding="utf-8")
    assert '"Action": "states:SendTaskSuccess"' in runbook and "NO_RESOURCE_WRITES" in runbook


def test_an_operator_deletes_one_case_by_its_id(monkeypatch: Any, capsys: Any) -> None:
    from test_long_cases import a_case

    from agentic_reporting.long_investigation import cases
    from agentic_reporting.long_investigation.records import iso
    from agentic_reporting.store import dynamodb
    from agentic_reporting.store.memory import MemoryStore
    from agentic_reporting.vectors_memory import MemoryVectors
    store, vectors, tables = MemoryStore(), MemoryVectors(), []
    index = cases.CaseIndex(vectors, "bucket", "cases-test", FakeEmbedder())
    monkeypatch.setattr(dynamodb, "DynamoStore", lambda table: tables.append(table) or store)
    monkeypatch.setattr(document_index, "_open_cases", lambda env: (index, "bucket"))
    kept = cases.Cases(store, index, rules.load())
    later = iso(time.time() + 86400)
    for name in ("long-1", "long-2"):
        kept.save(a_case(name, expires_at=later))
    assert document_index.main(["forget-case", "--env", "dev", "--id", "long-1"]) == 0
    assert tables == ["aref-dev-state"] and set(vectors._rows) == {"long-2"}
    assert kept.read("long-1", {"sales"}) is None and kept.mine("u:zoe") == ["long-2"]
    assert document_index.main(["forget-case", "--env", "dev", "--id", "long-1"]) == 1      # it says so
    assert "deleted the past case long-1" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        document_index.main(["forget-case", "--env", "dev"])


def test_the_script_makes_the_cases_index_once(monkeypatch: Any, capsys: Any) -> None:
    from agentic_reporting import aws_clients
    from agentic_reporting.long_investigation.cases import index_name
    aws = Account()
    aws.made.add("aref-dev-vectors-1")
    monkeypatch.setattr(aws_clients, "s3_vectors", lambda: aws)
    monkeypatch.setattr(document_index, "bucket_name", lambda env: f"aref-{env}-vectors-1")
    assert document_index.main(["cases", "--env", "dev"]) == 0
    assert document_index.main(["cases", "--env", "dev"]) == 0
    from agentic_reporting.embeddings import get_embedder
    name = index_name("adventureworks", get_embedder("titan"))
    assert name.startswith("cases-adventureworks-")
    made = [(kind, call["indexName"], call["dimension"], call["distanceMetric"]) for kind, call in aws.calls]
    assert made == [("index", name, 512, "cosine")]
    assert "is there" in capsys.readouterr().out
