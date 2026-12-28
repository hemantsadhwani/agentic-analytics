"""The demand-planning agent's infrastructure (ADR-0036), offline: the image holds the agent, the
deploy and promote workflows give its function URL the second permission and smoke test it, and
the Terraform keeps to the deploy role and the boundary. The resources themselves are checked by
``terraform test`` (infra/modules/app/tests/deploy.tftest.hcl, runs ``demand_*``)."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
INFRA = ROOT / "infra"
APP = INFRA / "modules" / "app"
WORKFLOWS = ROOT / ".github" / "workflows"
sys.path.insert(0, str(INFRA))

import package_pipeline_source  # noqa: E402

# --- the image -----------------------------------------------------------------------------------


def test_the_pipeline_image_holds_the_demand_agent() -> None:
    assert "demand_agent" in package_pipeline_source.FOLDERS
    docker = (ROOT / "forecasting" / "Dockerfile.lambda").read_text(encoding="utf-8")
    assert "COPY demand_agent ${LAMBDA_TASK_ROOT}/demand_agent" in docker
    # the pipeline keeps its own command; the two demand functions override it in Terraform
    assert docker.rstrip().endswith('CMD ["forecasting.lambda_handler.handler"]')


def _tree(root: Path, extra: dict[str, str]) -> None:
    base = {"forecasting/Dockerfile.lambda": "FROM x", "forecasting/requirements-lambda.txt": "",
            "forecasting/sql/demand_monthly.sql": "select 1", "infra/buildspec.yml": "version: 0.2",
            "agentic_reporting/__init__.py": "", "specs/a.yaml": "a: 1",
            **dict.fromkeys(package_pipeline_source.QUESTIONS, "{}")}
    for name, text in {**base, **extra}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")


def test_the_source_zip_packs_the_agent_and_its_hash_moves_the_tag(tmp_path: Path,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    import zipfile
    monkeypatch.setattr(package_pipeline_source, "ROOT", tmp_path)
    handlers = {"demand_agent/__init__.py": "", "demand_agent/lambda_front.py": "def handler(e, c): pass",
                "demand_agent/worker.py": "def handler(e, c): pass",
                "demand_agent/__pycache__/x.cpython-312.pyc": "skip me"}
    _tree(tmp_path, handlers)
    first = package_pipeline_source.build(tmp_path / "a.zip", "abc1234")
    names = zipfile.ZipFile(tmp_path / "a.zip").namelist()
    want = {"demand_agent/__init__.py", "demand_agent/lambda_front.py", "demand_agent/worker.py"}
    assert want <= set(names)
    assert not any("__pycache__" in n for n in names)
    (tmp_path / "demand_agent" / "worker.py").write_text("def handler(e, c): return 1", encoding="utf-8")
    second = package_pipeline_source.build(tmp_path / "b.zip", "abc1234")
    assert first["tag"] != second["tag"]   # a change in the agent is a new image, so a new deploy


def test_every_file_in_the_source_zip_is_readable_by_the_function_s_user(tmp_path: Path) -> None:
    """Lambda does not run as root. A file packed rw------- (Python's default for a ZipInfo)
    ends up in the image as root's own, and the function cannot import it: dev, 16 Dec 2026."""
    import zipfile
    package_pipeline_source.build(tmp_path / "s.zip", "abc1234")
    with zipfile.ZipFile(tmp_path / "s.zip") as z:
        names = z.namelist()
        assert "demand_agent/__init__.py" in names and "forecasting/lambda_handler.py" in names
        for info in z.infolist():
            assert (info.external_attr >> 16) & 0o777 == 0o644, info.filename


@pytest.mark.parametrize("missing", ["demand_agent/lambda_front.py", "demand_agent/worker.py"])
def test_the_source_zip_refuses_an_image_without_a_demand_handler(tmp_path: Path, missing: str,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(package_pipeline_source, "ROOT", tmp_path)
    present = {n: "" for n in ("demand_agent/lambda_front.py", "demand_agent/worker.py") if n != missing}
    _tree(tmp_path, present)
    with pytest.raises(SystemExit, match=missing):
        package_pipeline_source.build(tmp_path / "x.zip", "abc1234")


# --- the workflows -------------------------------------------------------------------------------


def _load(name: str) -> dict[str, Any]:
    data = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))
    data["on"] = data.pop(True, data.get("on"))
    return data


def _index(steps: list[dict], needle: str) -> int:
    return next(i for i, s in enumerate(steps) if needle in str(s.get("run", "")) + str(s.get("name", "")))


@pytest.mark.parametrize("name, job, env", [("deploy.yml", "dev", "dev"), ("promote.yml", "prod", "prod")])
def test_the_front_door_gets_the_url_permission_after_the_apply_and_is_smoke_tested(name: str, job: str,
                                                                                   env: str) -> None:
    steps = _load(name)["jobs"][job]["steps"]
    perm = _index(steps, "invoke the demand agent's front door")
    assert f"terraform -chdir=infra/envs/{env} output -raw demand_function" in steps[perm]["run"]
    assert 'python infra/function_url_access.py ensure --function "$FN"' in steps[perm]["run"]
    assert 'if [ -z "$FN" ]' in steps[perm]["run"]   # no agent (older release, no image): nothing to do
    smoke_step = _index(steps, "python infra/smoke.py")
    assert _index(steps, f"Apply {env}") < perm < smoke_step
    run = steps[smoke_step]["run"]
    assert 'python infra/function_url_access.py check --function "$DEMAND_FN"' in run
    assert 'ARGS+=(--demand "$DEMAND_URL")' in run and "output -raw demand_enabled" in run
    assert run.index('ARGS+=(--demand') < run.index("python infra/smoke.py")
    if name == "promote.yml":   # an older release has no demand outputs: never fail on that
        assert "output -raw demand_function 2>/dev/null || true" in steps[perm]["run"]
        assert "output -raw demand_agent_url 2>/dev/null || true" in run


def test_a_change_to_the_agent_deploys() -> None:
    assert "demand_agent/**" in _load("deploy.yml")["on"]["push"]["paths"]


# --- Terraform: the deploy role and the boundary --------------------------------------------------

DEMAND_TF = (APP / "demand.tf").read_text(encoding="utf-8")


def test_every_new_role_wears_the_boundary_and_every_name_fits_the_deploy_role() -> None:
    roles = re.findall(r'resource "aws_iam_role" "(\w+)" \{(.*?)\n\}', DEMAND_TF, re.S)
    assert {r for r, _ in roles} == {"demand", "demand_worker"}
    for _, body in roles:
        assert "permissions_boundary = local.boundary_arn" in body
    # functions, roles, the table and the log groups are named ${local.name}-... (aref-dev-* or
    # aref-prod-*): the only names the deploy role may create (infra/bootstrap/deploy_policy.json.tftpl)
    named = re.findall(r'\b(?:function_name|name)\s+=\s+"([^"]*\$\{local\.name\}[^"]*)"', DEMAND_TF)
    assert sorted(named) == sorted([
        "${local.name}-demand-tasks", "${local.name}-sales-assistant",
        "/aws/lambda/${local.name}-demand", "${local.name}-demand", "${local.name}-demand",
        "/aws/lambda/${local.name}-demand-worker",
        "${local.name}-demand-worker", "${local.name}-demand-worker",
    ]), named


def test_no_scan_no_table_admin_no_secrets_manager_and_nothing_always_on() -> None:
    for word in ("dynamodb:Scan", "dynamodb:*", "secretsmanager:", "provisioned_concurrency",
                 "reserved_concurrent_executions", "aws_cloudwatch_metric_alarm", "aws_scheduler_schedule"):
        assert word not in DEMAND_TF.replace("no Scan", ""), word


def test_secrets_manager_rights_stop_at_our_own_secrets() -> None:
    """The deploy role makes secrets named aref-dev-* and aref-prod-*; a function may only read one."""
    ours = re.compile(r"arn:aws:secretsmanager:x:x:secret:aref-(dev|prod)-\*")
    seen = {}
    for name in ("secrets_policy", "boundary", "deploy_policy"):
        text = (INFRA / "bootstrap" / f"{name}.json.tftpl").read_text(encoding="utf-8")
        policy = json.loads(re.sub(r"\$\{(\w+)\}", "x", text))
        seen[name] = [st for st in policy["Statement"] if "secretsmanager" in json.dumps(st)]
        assert all(ours.fullmatch(arn) for st in seen[name] for arn in st["Resource"]), name
    assert [st["Action"] for st in seen["boundary"]] == ["secretsmanager:GetSecretValue"]
    assert len(seen["secrets_policy"]) == 1 and seen["deploy_policy"] == []


def test_the_client_secret_is_marked_sensitive_where_it_flows() -> None:
    secret = "aws_cognito_user_pool_client.sales_assistant[0].client_secret"
    secrets_tf = (APP / "secrets.tf").read_text(encoding="utf-8")
    assert f"DEMAND_CLIENT_SECRET = local.demand_on ? sensitive({secret})" in secrets_tf
    assert secret not in DEMAND_TF
    outputs = "\n".join(p.read_text(encoding="utf-8") for p in
                        [*APP.glob("outputs*.tf"), APP / "demand.tf", APP / "secrets.tf",
                         *INFRA.glob("envs/*/outputs*.tf")])
    assert "client_secret" not in "".join(re.findall(r'output "\w+" \{.*?\n\}', outputs, re.S))


def test_the_chat_environment_carries_the_demand_map() -> None:
    api = (APP / "api.tf").read_text(encoding="utf-8")
    merge = api.split("chat_env = merge(")[1].split("\n  #")[0]
    assert "local.chat_investigate_env" in merge and "local.chat_demand_env" in merge
