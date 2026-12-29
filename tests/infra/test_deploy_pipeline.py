"""Prod and deploys from GitHub (ADR-0026), offline: the plan guard, the image promotion, the
deploy role's policy and the workload boundary (rendered from their templates), the trust
policy, the workflows and the state settings. No AWS call: ECR is a stub, and Terraform files
are read as text."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
INFRA = ROOT / "infra"
WORKFLOWS = ROOT / ".github" / "workflows"  # the repo root is the product root
sys.path.insert(0, str(INFRA))

import image_promote  # noqa: E402
import plan_guard  # noqa: E402

from agentic_reporting.core.agent_manifest import load_manifest  # noqa: E402
from agentic_reporting.core.prompts import agent_folder  # noqa: E402

# --- the plan guard ---------------------------------------------------------------------------


def _rc(addr: str, actions: list[str], previous: str | None = None) -> dict[str, Any]:
    rc: dict[str, Any] = {"address": addr, "change": {"actions": actions}}
    if previous:
        rc["previous_address"] = previous
    return rc


def _plan(*rcs: dict[str, Any]) -> dict[str, Any]:
    return {"format_version": "1.2", "resource_changes": list(rcs)}


def test_plan_guard_counts_like_terraform() -> None:
    s = plan_guard.summarise(_plan(
        _rc("module.app.aws_lambda_function.chat", ["update"]),
        _rc("module.app.aws_s3_object.site[\"web.js\"]", ["create"]),
        _rc("module.app.aws_dynamodb_table.state[0]", ["delete", "create"]),
        _rc("module.app.aws_sns_topic_subscription.email[0]", ["delete"]),
        _rc("module.app.aws_iam_role.chat", ["no-op"]),
    ))
    # a replace counts once as an add and once as a destroy, as `terraform plan` prints it
    assert plan_guard.counts_line(s) == "Plan: 2 to add, 1 to change, 2 to destroy."
    assert s["replace"] == ["module.app.aws_dynamodb_table.state[0]"]


def test_plan_guard_moves_are_not_changes() -> None:
    s = plan_guard.summarise(_plan(
        _rc("module.app.aws_ecr_repository.pipeline[0]", ["no-op"], "module.app.aws_ecr_repository.pipeline"),
        _rc("module.app.aws_iam_role.codebuild[0]", ["update"], "module.app.aws_iam_role.codebuild"),
    ))
    assert plan_guard.counts_line(s) == "Plan: 0 to add, 1 to change, 0 to destroy."
    assert len(s["moved"]) == 2


def test_plan_guard_stops_a_delete_unless_asked(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps(_plan(_rc("module.app.aws_lambda_function.pipeline[0]", ["delete"]))),
                    encoding="utf-8")
    summary = tmp_path / "summary.md"
    assert plan_guard.main([str(plan), "--summary", str(summary)]) == 1
    assert "STOP" in capsys.readouterr().out
    assert "0 to add, 0 to change, 1 to destroy" in summary.read_text(encoding="utf-8")
    assert plan_guard.main([str(plan), "--allow-destroy"]) == 0


def test_plan_guard_passes_a_clean_plan(tmp_path: Path) -> None:
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps(_plan(_rc("module.app.aws_lambda_function.chat", ["update"]))),
                    encoding="utf-8")
    assert plan_guard.main([str(plan)]) == 0


# --- the image: found by content, released by digest -------------------------------------------


class AlreadyExists(Exception):
    pass


class NotFound(Exception):
    pass


class StubECR:
    """The five ECR calls image_promote makes, over an in-memory repository."""

    class exceptions:  # noqa: N801 (boto3's shape: client.exceptions.<Name>)
        ImageAlreadyExistsException = AlreadyExists
        ImageNotFoundException = NotFound

    def __init__(self) -> None:
        self.images: list[dict[str, Any]] = []  # imageDigest, imageTags, imagePushedAt, manifest
        self.puts: list[dict[str, Any]] = []

    def add(self, digest: str, tags: list[str], day: int, manifest: str = '{"schemaVersion":2}') -> None:
        self.images.append({"imageDigest": digest, "imageTags": tags, "manifest": manifest,
                            "imagePushedAt": datetime(2026, 12, day, tzinfo=UTC)})

    def get_paginator(self, name: str) -> Any:
        assert name == "describe_images"
        stub = self

        class Pager:
            def paginate(self, **kw: Any) -> list[dict[str, Any]]:
                assert kw["filter"] == {"tagStatus": "TAGGED"}
                details = [{k: v for k, v in i.items() if k != "manifest"} for i in stub.images]
                return [{"imageDetails": details[:1]}, {"imageDetails": details[1:]}]

        return Pager()

    def describe_repositories(self, repositoryNames: list[str]) -> dict[str, Any]:  # noqa: N803
        uri = f"{REGISTRY}/{repositoryNames[0]}"
        return {"repositories": [{"repositoryUri": uri}]}

    def describe_images(self, repositoryName: str, imageIds: list[dict[str, str]]) -> dict[str, Any]:  # noqa: N803
        tag = imageIds[0]["imageTag"]
        if not any(tag in i["imageTags"] for i in self.images):
            raise NotFound(tag)  # what boto3 does for a tag that does not exist
        return {"imageDetails": [{"imageDigest": i["imageDigest"]}
                                 for i in self.images if tag in i["imageTags"]]}

    def batch_get_image(self, repositoryName: str, imageIds: list[dict[str, str]],  # noqa: N803
                        acceptedMediaTypes: list[str]) -> dict[str, Any]:  # noqa: N803
        d = imageIds[0]["imageDigest"]
        return {"images": [{"imageManifest": i["manifest"],
                            "imageManifestMediaType": "application/vnd.docker.distribution.manifest.v2+json"}
                           for i in self.images if i["imageDigest"] == d], "failures": []}

    def put_image(self, **kw: Any) -> dict[str, Any]:
        self.puts.append(kw)
        img = next(i for i in self.images if i["imageDigest"] == kw["imageDigest"])
        if kw["imageTag"] in img["imageTags"]:
            raise AlreadyExists(kw["imageTag"])
        img["imageTags"].append(kw["imageTag"])
        return {}


def test_same_source_content_reuses_the_image_built_for_another_commit() -> None:
    ecr = StubECR()
    ecr.add("sha256:old", ["aaaaaaa-0123456789"], 1)
    ecr.add("sha256:new", ["bbbbbbb-0123456789", "latest"], 3)
    ecr.add("sha256:other", ["ccccccc-9999999999"], 4)
    found = image_promote.find_tag(ecr, "aref-dev-pipeline", "ddddddd-0123456789")
    assert found == ("bbbbbbb-0123456789", False)


def test_new_source_content_means_a_build() -> None:
    ecr = StubECR()
    ecr.add("sha256:x", ["aaaaaaa-0123456789", "release-aaaaaaa"], 1)
    found = image_promote.find_tag(ecr, "aref-dev-pipeline", "eeeeeee-5555555555")
    assert found == ("eeeeeee-5555555555", True)


def test_latest_and_release_tags_are_never_picked() -> None:
    ecr = StubECR()
    ecr.add("sha256:x", ["latest", "release-0123456789"], 1)
    assert image_promote.find_tag(ecr, "aref-dev-pipeline", "fffffff-0123456789")[1] is True


def test_release_tags_the_same_bytes_and_returns_a_digest_uri(capsys: pytest.CaptureFixture) -> None:
    ecr = StubECR()
    manifest = '{"schemaVersion": 2, "layers": ["exact bytes, spaces kept"]}'
    ecr.add("sha256:" + "a" * 64, ["bbbbbbb-0123456789"], 2, manifest)
    assert image_promote.main(["release", "--repository", "aref-dev-pipeline", "--tag", "bbbbbbb-0123456789",
                               "--release-tag", "release-bbbbbbb"], ecr=ecr) == 0
    out = dict(line.split("=", 1) for line in capsys.readouterr().out.splitlines())
    assert out["image_uri"] == f"{REGISTRY}/aref-dev-pipeline@sha256:{'a' * 64}"
    put = ecr.puts[0]
    assert put["imageManifest"] == manifest and put["imageDigest"] == "sha256:" + "a" * 64
    # a re-run of the same commit is not an error
    again = image_promote.release(ecr, "aref-dev-pipeline", "bbbbbbb-0123456789", "release-bbbbbbb")
    assert again["note"] == "already tagged"


def test_resolve_prints_the_digest_and_stops_on_a_missing_tag(capsys: pytest.CaptureFixture) -> None:
    ecr = StubECR()
    ecr.add("sha256:" + "b" * 64, ["ccccccc-0123456789", "release-ccccccc"], 2)
    assert image_promote.main(["resolve", "--repository", "aref-dev-pipeline", "--tag", "release-ccccccc"],
                              ecr=ecr) == 0
    assert f"image_uri={REGISTRY}/aref-dev-pipeline@sha256:{'b' * 64}" in capsys.readouterr().out
    assert not ecr.puts  # resolve changes nothing
    with pytest.raises(SystemExit, match="no image"):
        image_promote.main(["resolve", "--repository", "aref-dev-pipeline", "--tag", "release-0000000"],
                           ecr=ecr)


def test_release_tag_must_be_one_the_lifecycle_rule_keeps() -> None:
    with pytest.raises(SystemExit):
        image_promote.main(["release", "--repository", "r", "--tag", "a-1", "--release-tag", "prod-1"],
                           ecr=StubECR())


def test_a_tag_without_a_content_hash_is_refused() -> None:
    with pytest.raises(SystemExit):
        image_promote.content_part("latest")


class RepoNotFound(Exception):
    pass


class NoRepoECR(StubECR):
    """ECR before dev's first apply made the repository: boto3 raises on describe_images."""

    class exceptions(StubECR.exceptions):  # noqa: N801
        RepositoryNotFoundException = RepoNotFound

    def get_paginator(self, name: str) -> Any:
        class Pager:
            def paginate(self, **kw: Any) -> Any:
                raise RepoNotFound(kw["repositoryName"])

        return Pager()


def test_find_missing_ok_says_nothing_to_build_before_the_repository_exists(
        capsys: pytest.CaptureFixture) -> None:
    """ADR-0029: the first deploy makes the service repository; that run builds no image and
    leaves the API on the zip function (an empty tag), instead of failing the deploy."""
    assert image_promote.main(["find", "--missing-ok", "--repository", "aref-dev-service",
                               "--tag", "abc1234-0123456789"], ecr=NoRepoECR()) == 0
    out = capsys.readouterr().out.splitlines()
    assert out == ["tag=", "build=false", "repository=missing"]
    with pytest.raises(RepoNotFound):  # without the flag, a missing repository is an error
        image_promote.main(["find", "--repository", "aref-dev-service", "--tag", "abc1234-0123456789"],
                           ecr=NoRepoECR())


def test_find_missing_ok_changes_nothing_when_the_repository_exists(capsys: pytest.CaptureFixture) -> None:
    ecr = StubECR()
    ecr.add("sha256:" + "a" * 64, ["1111111-0123456789"], 1)
    image_promote.main(["find", "--missing-ok", "--repository", "aref-dev-service",
                        "--tag", "2222222-0123456789"], ecr=ecr)
    assert capsys.readouterr().out.splitlines() == ["tag=1111111-0123456789", "build=false"]


# --- the agent service image's source and the smoke test's service check (ADR-0029) ------------

import package_service_source  # noqa: E402
import smoke  # noqa: E402


def test_service_source_zip_entries_are_readable_by_any_user(tmp_path: Path) -> None:
    """Built on Linux in CI, a mode-0 entry unzips as unreadable; the image runs as non-root."""
    import zipfile
    ctx = tmp_path / "ctx"
    (ctx / "app").mkdir(parents=True)
    (ctx / "app" / "x.py").write_text("x = 1", encoding="utf-8")
    out = tmp_path / "s.zip"
    package_service_source.write_zip(ctx, out, "abc1234")
    for info in zipfile.ZipFile(out).infolist():
        assert (info.external_attr >> 16) & 0o444 == 0o444, info.filename


class _Resp:
    def __init__(self, headers: dict[str, str]) -> None:
        self.headers = headers

    def __enter__(self) -> _Resp:
        return self

    def __exit__(self, *a: Any) -> None:
        return None


def test_smoke_tells_the_service_from_the_zip(monkeypatch: pytest.MonkeyPatch) -> None:
    """The service stamps x-request-id on every /api response; the zip function never does."""
    stamped = _Resp({"x-request-id": "c591f744b567"})
    monkeypatch.setattr(smoke.urllib.request, "urlopen", lambda req, timeout: stamped)
    assert smoke.served_by_service("https://example.invalid/api/health") is True
    monkeypatch.setattr(smoke.urllib.request, "urlopen", lambda req, timeout: _Resp({}))
    assert smoke.served_by_service("https://example.invalid/api/health") is False


# --- the deploy role and the boundary, rendered as Terraform renders them ----------------------

ACCOUNT = "111122223333"
REGISTRY = f"{ACCOUNT}.dkr.ecr.ap-south-1.amazonaws.com"
TEMPLATE_VARS = {"account_id": ACCOUNT, "region": "ap-south-1", "state_bucket": f"aref-tfstate-{ACCOUNT}",
                 "boundary_name": "aref-workload-boundary", "embed_model": "amazon.titan-embed-text-v2:0"}
TITAN_ARN = f"arn:aws:bedrock:ap-south-1::foundation-model/{TEMPLATE_VARS['embed_model']}"
READ_PREFIXES = ("Get", "List", "Describe")
GRAPH_QUERY_ACTIONS = {f"neptune-graph:{a}" for a in (
    "StartGraph", "ReadDataViaQuery", "WriteDataViaQuery", "DeleteDataViaQuery", "GetQuery", "CancelQuery")}
GUARDDUTY_SERVICE = "malware-protection-plan.guardduty.amazonaws.com"
GUARDDUTY_RULE = (f"arn:aws:events:ap-south-1:{ACCOUNT}:rule/"
                  "DO-NOT-DELETE-AmazonGuardDutyMalwareProtectionS3*")
# Writes that may name "*": AWS gives these actions no resource to name. Each is listed by hand.
NO_RESOURCE_WRITES = {"ecr:GetAuthorizationToken"}  # returns a login token; every push is checked per repo
# Writes on a resource that has no name or tag to scope by. Each is listed by hand, with why.
UNSCOPED_WRITES = {
    # CloudFront refuses to delete an origin access control that a distribution uses, so the
    # only ones this can delete are unused ones. Update is NOT granted (it could change another's).
    "cloudfront:DeleteOriginAccessControl",
    # ADR-0031: the page's security headers. A response headers policy has a generated id, no
    # name in its ARN and no tags, so these cannot be scoped to the product. The account had no
    # custom policy on 8 Dec 2026 (list-response-headers-policies --type custom: none); CloudFront
    # refuses to delete a policy a distribution uses. Granted with that known gap.
    "cloudfront:CreateResponseHeadersPolicy",
    "cloudfront:UpdateResponseHeadersPolicy",
    "cloudfront:DeleteResponseHeadersPolicy",
    # ADR-0038: Terraform checks a state machine's definition before it creates one. AWS
    # evaluates this action on stateMachine:* (no name yet); it reads JSON and changes nothing.
    "states:ValidateStateMachineDefinition",
}


def render(name: str) -> dict[str, Any]:
    text = (INFRA / "bootstrap" / name).read_text(encoding="utf-8")
    assert "%{" not in text, "no template directives: the test renders ${...} only"
    used = set(re.findall(r"\$\{(\w+)\}", text))
    assert used <= set(TEMPLATE_VARS), f"unknown template variables {used - set(TEMPLATE_VARS)}"
    return json.loads(re.sub(r"\$\{(\w+)\}", lambda m: TEMPLATE_VARS[m.group(1)], text))


def as_list(v: Any) -> list[str]:
    return v if isinstance(v, list) else [v]


def is_read(action: str) -> bool:
    return action.split(":", 1)[1].startswith(READ_PREFIXES)


def tag_guarded(st: dict[str, Any]) -> bool:
    """On a resource tagged as this product's, or (create) only with that tag on the request."""
    eq = st.get("Condition", {}).get("StringEquals", {})
    return "agentic-ref" in (eq.get("aws:ResourceTag/project"), eq.get("aws:RequestTag/project"))


@pytest.fixture(params=["deploy_policy.json.tftpl", "boundary.json.tftpl",
                        "guardrail_policy.json.tftpl", "malware_scan_policy.json.tftpl"])
def policy(request: pytest.FixtureRequest) -> dict[str, Any]:
    return render(request.param)


def test_policy_never_writes_to_star_without_a_condition(policy: dict[str, Any]) -> None:
    for st in policy["Statement"]:
        if st["Effect"] != "Allow" or "*" not in as_list(st.get("Resource", [])):
            continue
        writes = [a for a in as_list(st["Action"]) if not is_read(a) and a not in NO_RESOURCE_WRITES]
        assert not writes or "Condition" in st, f"{st['Sid']}: write actions {writes} on Resource '*'"
        assert all("*" not in a.split(":", 1)[1] for a in as_list(st["Action"])), \
            f"{st['Sid']}: a wildcard action on Resource '*'"


def test_policy_allows_only_this_product(policy: dict[str, Any]) -> None:
    text = json.dumps(policy)
    assert "agentic-demo" not in text
    for st in policy["Statement"]:
        if st["Effect"] != "Allow":
            continue
        assert "NotResource" not in st and "NotAction" not in st, f"{st['Sid']}: Allow with Not*"
        actions = as_list(st["Action"])
        for res in as_list(st["Resource"]):
            named = "aref-" in res or res == TITAN_ARN
            # Neptune graph ARNs carry a generated id (graph/g-...), never a name, and Neptune does
            # not evaluate tags for queries (nor for the StartGraph a query makes on an idle graph
            # session). So queries name every graph in this account; create, change and delete are
            # tag-guarded above (ADR-0030).
            graph_queries = (res == f"arn:aws:neptune-graph:ap-south-1:{ACCOUNT}:graph/*"
                             and st["Sid"] in ("AppGraphQueries", "AppGraphsQueryNoTagKey")
                             and "Condition" not in st and set(actions) <= GRAPH_QUERY_ACTIONS)
            # Models in the other Asia Pacific regions (ADR-0038): invoke only, and only when the
            # call came through one of this account's apac. inference profiles in this region.
            apac_route = (st["Sid"] == "ModelsAcrossAsiaPacific"
                          and all(a.startswith("bedrock:Invoke") for a in actions)
                          and st.get("Condition", {}).get("StringLike", {}).get("bedrock:InferenceProfileArn")
                          == f"arn:aws:bedrock:ap-south-1:{ACCOUNT}:inference-profile/apac.*")
            # GuardDuty keeps one EventBridge rule of its own for the upload scan (ADR-0048). It has
            # GuardDuty's name, not the product's, so the write is held to rules GuardDuty manages.
            managed_by = st.get("Condition", {}).get("StringLike", {}).get("events:ManagedBy")
            guardduty_rule = (st["Sid"] == "KeepGuardDutysOwnRule" and res == GUARDDUTY_RULE
                              and managed_by == GUARDDUTY_SERVICE)
            ok = (named or tag_guarded(st) or graph_queries or apac_route or guardduty_rule
                  or all(is_read(a) for a in actions)
                  or set(actions) <= NO_RESOURCE_WRITES | UNSCOPED_WRITES
                  or (st["Sid"] in ("Models", "MlflowApps") and "Condition" not in st and all(
                      a.startswith(("bedrock:Invoke", "sagemaker:CallMlflowAppApi")) for a in actions)))
            assert ok, f"{st['Sid']}: {actions} on {res} is not scoped to the product"


def test_deploy_role_guards() -> None:
    p = render("deploy_policy.json.tftpl")
    by_sid = {st["Sid"]: st for st in p["Statement"]}
    deny_iam = by_sid["DenyIamOutsideTheAppRoles"]
    assert deny_iam["Effect"] == "Deny" and deny_iam["Action"] == "iam:*"
    assert sorted(deny_iam["NotResource"]) == [f"arn:aws:iam::{ACCOUNT}:role/aref-dev-*",
                                               f"arn:aws:iam::{ACCOUNT}:role/aref-prod-*"]
    roles = by_sid["AppRolesOnlyWithTheBoundary"]
    assert "iam:CreateRole" in roles["Action"] and "iam:PutRolePolicy" in roles["Action"]
    boundary = roles["Condition"]["StringEquals"]["iam:PermissionsBoundary"]
    assert boundary.endswith(":policy/aref-workload-boundary")
    deny = {a for st in p["Statement"] if st["Effect"] == "Deny" for a in as_list(st.get("Action", []))}
    assert {"iam:AttachRolePolicy", "iam:DeleteRolePermissionsBoundary", "cloudfront:TagResource",
            "cognito-idp:TagResource"} <= deny
    # resources with random ids are never created by CI: no CreateDistribution, CreateApi, CreateUserPool
    allowed = {a for st in p["Statement"] if st["Effect"] == "Allow" for a in as_list(st["Action"])}
    assert not {"cloudfront:CreateDistribution", "cognito-idp:CreateUserPool"} & allowed
    assert all(r.endswith("/apis/*") for st in p["Statement"] if st["Effect"] == "Allow"
               for r in as_list(st["Resource"]) if ":apigateway:" in r)
    # the state bucket: its objects only, and the lock file is the only thing it may delete
    assert by_sid["StateLockFiles"]["Resource"].endswith("/aref/*.tflock")
    region = by_sid["DenyOutsideTheRegion"]["Condition"]["StringNotEquals"]["aws:RequestedRegion"]
    assert region == "ap-south-1"


def test_boundary_covers_what_the_live_roles_use() -> None:
    """Every action the module's role policies grant must fit under the boundary, or a live
    dev role would lose a right the moment it wears the boundary."""
    b = render("boundary.json.tftpl")
    allowed = [a for st in b["Statement"] for a in as_list(st["Action"])]

    def covered(action: str) -> bool:
        return any(action == a or (a.endswith(":*") and action.startswith(a[:-1])) for a in allowed)

    hcl = "\n".join(p.read_text(encoding="utf-8") for p in (INFRA / "modules" / "app").glob("*.tf"))
    used = set(re.findall(r'"((?:s3|dynamodb|logs|bedrock|lambda|ecr|sagemaker|events):[A-Za-z]+)"', hcl))
    used -= {"lambda:FunctionUrlAuthType", "lambda:InvokedViaFunctionUrl", "s3:prefix",
             "events:ManagedBy"}                                             # condition keys, not actions
    missing = sorted(a for a in used if not covered(a))
    assert not missing, f"the boundary misses {missing}"


def test_guardrail_rights_are_tag_guarded_and_cannot_untag() -> None:
    """The deploy role's guardrail policy (ADR-0034): every write needs the product's tag on the
    request or on the guardrail, nothing removes a tag, and the boundary applies only tagged
    guardrails."""
    p = render("guardrail_policy.json.tftpl")
    actions = {a for st in p["Statement"] for a in as_list(st["Action"])}
    assert not {a for a in actions if "Untag" in a or a.endswith("*")}
    for st in p["Statement"]:
        if not all(is_read(a) for a in as_list(st["Action"])):
            assert tag_guarded(st), f"{st['Sid']} is not tag-guarded"
    b = {st["Sid"]: st for st in render("boundary.json.tftpl")["Statement"]}
    assert b["ApplyAppGuardrails"]["Action"] == "bedrock:ApplyGuardrail"
    assert tag_guarded(b["ApplyAppGuardrails"])
    oidc = (INFRA / "bootstrap" / "oidc.tf").read_text(encoding="utf-8")
    assert 'policy_arn = aws_iam_policy.deploy_guardrails.arn' in oidc


def test_the_upload_scan_rights_are_tag_guarded_and_pass_only_the_scan_roles() -> None:
    """ADR-0048. The deploy role makes a scan only with the product's tag, never removes a tag, and
    hands GuardDuty the two scan roles and no other. Both policies stay under IAM's length limit."""
    p = {st["Sid"]: st for st in render("malware_scan_policy.json.tftpl")["Statement"]}
    passing = p.pop("PassTheScanRolesToGuardDutyOnly")
    roles = f"arn:aws:iam::{ACCOUNT}:role/"
    assert passing["Resource"] == [f"{roles}aref-dev-ingest-scan", f"{roles}aref-prod-ingest-scan"]
    assert passing["Condition"] == {"StringEquals": {"iam:PassedToService": GUARDDUTY_SERVICE}}
    for st in p.values():
        assert tag_guarded(st), f"{st['Sid']} is not tag-guarded"
        assert not [a for a in as_list(st["Action"]) if "Untag" in a or a.endswith("*")]
    oidc = (INFRA / "bootstrap" / "oidc.tf").read_text(encoding="utf-8")
    assert "policy_arn = aws_iam_policy.deploy_malware_scan.arn" in oidc
    for name in ("malware_scan_policy.json.tftpl", "boundary.json.tftpl"):
        assert len(json.dumps(render(name), separators=(",", ":"))) < 6144, f"{name}: over IAM's limit"


@pytest.mark.parametrize("name, env", [("deploy.yml", "DEV"), ("promote.yml", "PROD")])
def test_the_sender_list_reaches_every_plan_from_a_secret(name: str, env: str) -> None:
    """ADR-0048: deploy logs are public, so the list is a secret. A plan without it would stop."""
    steps = [s for job in load(name)["jobs"].values() for s in job["steps"]]
    plans = [s for s in steps if "plan -out=" in str(s.get("run", ""))]
    assert len(plans) == 2
    want = f"${{{{ secrets.INGEST_APPROVED_SENDERS_{env} }}}}"
    assert all(step["env"]["TF_VAR_ingest_approved_senders"] == want for step in plans)


def test_the_release_name_reaches_every_plan() -> None:
    """ADR-0057: AR_RELEASE, on every model call's span, is the release that is deployed."""
    deploy = [step["run"] for step in load("deploy.yml")["jobs"]["dev"]["steps"]
              if "plan -out=" in str(step.get("run", ""))]
    assert len(deploy) == 2
    assert all('-var "release=release-${GITHUB_SHA::7}"' in run for run in deploy)
    assert load("promote.yml")["jobs"]["prod"]["env"]["TF_VAR_release"] == "${{ inputs.release }}"


def test_release_json_holds_the_release_record(tmp_path: Path) -> None:
    """The release step's own script, run here: the record's keys next to what the deploy knows."""
    steps = load("deploy.yml")["jobs"]["dev"]["steps"]
    run = next(step for step in steps if step.get("id") == "release")["run"]
    script = run.split("<<'EOF'\n")[1].split("\nEOF")[0]
    done = subprocess.run([sys.executable, "-c", script, "release-abc1234", "img", "zip", "svc", "web"],
                          cwd=ROOT, capture_output=True, text=True, check=True,
                          env={**os.environ, "GITHUB_SHA": "abc1234def", "GITHUB_RUN_ID": "7"})
    release = json.loads(done.stdout)
    assert release["release"] == "release-abc1234" and release["commit"] == "abc1234def"
    assert release["image_uri"] == "img" and release["zip_sha256"] == "zip"
    assert "sales_chat" in release["agents"] and release["specs"]


# Terraform's name of a switch, the GitHub variable that sets it on prod, and its value when that is unset.
PROD_SWITCHES = [("sales_pipeline_enabled", "PROD_SALES_PIPELINE", "false"),
                 ("sales_warehouse", "PROD_SALES_WAREHOUSE", "off"),
                 ("long_investigations_enabled", "PROD_LONG_INVESTIGATIONS", "false"),
                 ("control_tower_enabled", "PROD_CONTROL_TOWER", "false"),
                 ("tickets_enabled", "PROD_TICKETS", "false"),
                 ("jira_secret_name", "PROD_JIRA_SECRET_NAME", ""),
                 ("improvement_enabled", "PROD_IMPROVEMENT", "false")]


@pytest.mark.parametrize(("switch", "variable", "off"), PROD_SWITCHES)
def test_a_prod_switch_comes_from_a_github_variable_and_is_off_when_unset(switch: str, variable: str,
                                                                          off: str) -> None:
    """A part is switched on by promoting the same release again. The workflow, Terraform's own default and
    the runbook's table say the same."""
    env = load("promote.yml")["jobs"]["prod"]["env"]
    assert env[f"TF_VAR_{switch}"] == f"${{{{ vars.{variable} || '{off}' }}}}"
    declared = (INFRA / "envs" / "prod" / "variables.tf").read_text(encoding="utf-8")
    block = declared.split(f'variable "{switch}"')[1].split("\n}")[0]
    assert re.search(r'default\s+= "?([a-z]*)"?', block).group(1) == off
    assert f"GitHub variable {variable}." in block
    runbook = (ROOT / "docs" / "runbooks" / "prod_and_deploys.md").read_text(encoding="utf-8")
    assert f"| `{variable}` |" in runbook


def test_every_variable_for_a_prod_switch_is_in_the_list_above() -> None:
    env = load("promote.yml")["jobs"]["prod"]["env"]
    set_by_github = {name for name, value in env.items()
                     if name.startswith("TF_VAR_") and "vars.PROD_" in value}
    assert set_by_github == {f"TF_VAR_{switch}" for switch, _, _ in PROD_SWITCHES}


def test_a_promote_does_not_read_a_sales_database_that_was_never_filled() -> None:
    """ADR-0050: the app opens the names file at the start. Without it, "read" would take prod down."""
    steps = load("promote.yml")["jobs"]["prod"]["steps"]
    place = next(i for i, step in enumerate(steps) if "sales_names.sqlite" in str(step.get("run", "")))
    assert steps[place]["if"] == "env.TF_VAR_sales_warehouse == 'read'"
    assert "aref-prod-artifacts-$ACCOUNT" in steps[place]["run"] and "exit 1" in steps[place]["run"]
    assert place < next(i for i, step in enumerate(steps) if "eval.release_gate" in str(step.get("run", "")))
    warehouse = (INFRA / "modules" / "app" / "warehouse.tf").read_text(encoding="utf-8")
    assert re.search(r'names_key\s+= "data/sales_names.sqlite"', warehouse)


def test_document_screening_is_off_in_both_environments() -> None:
    for env in ("dev", "prod"):
        text = (INFRA / "envs" / env / "variables.tf").read_text(encoding="utf-8")
        switch = text.split('variable "document_screening_enabled"')[1].split("\n}")[0]
        assert re.search(r"default\s+= false", switch)


def test_the_deploy_role_fills_the_document_indexes_and_cannot_delete_one() -> None:
    policy = render("document_index_policy.json.tftpl")["Statement"]
    boundary = {st["Sid"]: st for st in render("boundary.json.tftpl")["Statement"]}["AppDocumentIndexes"]
    for st in [*policy, boundary]:
        assert all(a.startswith("s3vectors:") and "*" not in a for a in as_list(st["Action"]))
        assert not {"s3vectors:DeleteIndex", "s3vectors:DeleteVectorBucket"} & set(st["Action"])
        assert all(r.split(":bucket/")[1] in ("aref-dev-*", "aref-prod-*") for r in as_list(st["Resource"]))
    assert not [a for a in boundary["Action"] if a.startswith("s3vectors:Create")]     # the deploy only
    oidc = (INFRA / "bootstrap" / "oidc.tf").read_text(encoding="utf-8")
    assert "policy_arn = aws_iam_policy.deploy_document_index.arn" in oidc


def test_both_workflows_fill_the_index_before_the_plan() -> None:
    for name, env in (("deploy", "dev"), ("promote", "prod")):
        text = (ROOT / ".github" / "workflows" / f"{name}.yml").read_text(encoding="utf-8")
        fill = text.index(f"infra/document_index.py fill --env {env}")
        assert fill < text.index(f"-chdir=infra/envs/{env} plan")


def test_trust_is_exact_and_for_main_and_prod_only() -> None:
    oidc = (INFRA / "bootstrap" / "oidc.tf").read_text(encoding="utf-8")
    assert "StringLike" not in oidc
    assert ':ref:refs/heads/${var.deploy_branch}"' in oidc and ':environment:${var.prod_environment}"' in oidc
    assert 'values   = ["sts.amazonaws.com"]' in oidc
    call = oidc.split('templatefile("${path.module}/deploy_policy.json.tftpl"')[1].split("})")[0]
    keys = set(re.findall(r"^\s+(\w+)\s+=", call, re.M))
    assert keys == set(TEMPLATE_VARS)


# --- the workflows --------------------------------------------------------------------------------


def assert_every_apply_is_a_guarded_saved_plan(text: str) -> list[str]:
    """Each `terraform apply` applies a plan file that was saved, shown as JSON and passed
    through the plan guard; returns the plan files applied, in order."""
    outs = re.findall(r"terraform -chdir=infra/envs/\w+ plan -out=(\S+)", text)
    shown = dict(re.findall(r"terraform -chdir=infra/envs/\w+ show -json (\S+) > (\S+)", text))
    guarded = re.findall(r"python infra/plan_guard.py (\S+)", text)
    applies = re.findall(r"terraform -chdir=infra/envs/\w+ apply (\S+)", text)
    assert applies == outs, (applies, outs)
    assert sorted(shown) == sorted(outs) and sorted(shown.values()) == sorted(guarded)
    assert text.count("plan_guard.py") == len(outs)
    return applies


def load(name: str) -> dict[str, Any]:
    data = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))
    data["on"] = data.pop(True, data.get("on"))  # YAML 1.1 reads the key `on` as true
    return data


@pytest.mark.parametrize("name", ["ci.yml", "deploy.yml", "promote.yml", "destroy.yml"])
def test_workflows_parse_and_hold_no_keys(name: str) -> None:
    wf = load(name)
    text = (WORKFLOWS / name).read_text(encoding="utf-8")
    assert wf["jobs"]
    assert "aws-access-key-id" not in text and "secrets.AWS" not in text
    for job_name, job in wf["jobs"].items():
        uses_aws = any("configure-aws-credentials" in str(s.get("uses", "")) for s in job.get("steps", []))
        if uses_aws:
            assert job.get("permissions", {}).get("id-token") == "write", job_name
            assert all("configure-aws-credentials@v6" in s["uses"] for s in job["steps"]
                       if "configure-aws-credentials" in str(s.get("uses", "")))


def test_a_push_deploys_dev_only_and_keeps_a_release() -> None:
    wf = load("deploy.yml")
    jobs = wf["jobs"]
    assert wf["on"]["push"]["branches"] == ["main"] and "workflow_dispatch" in wf["on"]
    assert wf["permissions"] == {"contents": "read"}  # each AWS job asks for id-token itself
    assert list(jobs) == ["subject", "build", "dev"]  # no prod job: prod is promoted by hand
    assert jobs["dev"]["needs"] == "build"
    assert "environment" not in jobs["dev"]  # dev's token says ref:refs/heads/main
    assert wf["concurrency"]["cancel-in-progress"] is False
    text = (WORKFLOWS / "deploy.yml").read_text(encoding="utf-8")
    assert "envs/prod" not in text
    assert text.count("sha256sum -c") == 1  # the chat zip; web.zip is checked by site_upload.py --sha256
    # every terraform apply applies a saved, guarded plan; the second one only routes the AG-UI
    # paths, on the run that first makes the function URL (ADR-0031)
    assert assert_every_apply_is_a_guarded_saved_plan(text) == ["tfplan", "tfplan-agui"]
    # the release: the image tag, and the exact zip with its sha256 and release.json in S3
    release = next(s for s in jobs["dev"]["steps"] if s.get("id") == "release")["run"]
    assert "image_promote.py release" in release and 'REL="release-${GITHUB_SHA::7}"' in release
    assert 'DEST="s3://$ART/releases/${GITHUB_SHA::7}"' in release
    for name in ("chat_lambda.zip", "chat_lambda.zip.sha256", "release.json"):
        assert f'"$DEST/{name}"' in release
    # ADR-0029: the service image is built once, released under the same tag, named in release.json,
    # its tag reaches the dev plan, and the smoke test then demands FastAPI answered
    build = jobs["build"]
    service = next(st for st in build["steps"] if st.get("id") == "service")["run"]
    assert "infra/package_service_source.py |" in service and "find --missing-ok" in service
    assert "linux_deps.py service --check --write" in service
    assert build["outputs"]["service_tag"] == "${{ steps.service.outputs.tag }}"
    assert '-var "service_image_tag=$SVC_TAG"' in text
    assert '--repository "$DEV_SERVICE_REPOSITORY" --tag "$SVC_TAG"' in release
    assert '"service_image_uri": service' in release
    assert "--expect-service" in text
    smoke = [i for i, s in enumerate(jobs["dev"]["steps"]) if "smoke.py" in str(s.get("run", ""))][0]
    assert smoke < [i for i, s in enumerate(jobs["dev"]["steps"]) if s.get("id") == "release"][0]


def test_promote_is_manual_typed_and_checks_what_it_promotes() -> None:
    wf = load("promote.yml")
    assert list(wf["on"]) == ["workflow_dispatch"]  # never on a push
    inputs = wf["on"]["workflow_dispatch"]["inputs"]
    assert set(inputs) == {"release", "confirm"} and all(i["required"] for i in inputs.values())
    check, prod = wf["jobs"]["check"], wf["jobs"]["prod"]
    check_run = check["steps"][-1]["run"]
    assert '"$CONFIRM" != "promote"' in check_run and "^release-[0-9a-f]{7}$" in check_run
    assert prod["needs"] == "check" and prod["if"] == "github.ref == 'refs/heads/main'"
    assert prod["environment"]["name"] == "prod"  # the OIDC sub ...:environment:prod the role trusts
    assert prod["permissions"]["id-token"] == "write"
    assert wf["concurrency"]["group"] == load("deploy.yml")["concurrency"]["group"]
    text = (WORKFLOWS / "promote.yml").read_text(encoding="utf-8")
    find = next(s for s in prod["steps"] if "Find the release" in s.get("name", ""))["run"]
    assert "No release $RELEASE in S3" in find  # no zip: refused
    assert "image_promote.py resolve" in find and '[ "$IMAGE_URI" = "$WANT" ]' in find  # no image: refused
    assert "sha256sum -c chat_lambda.zip.sha256" in find
    # ADR-0029: a named service image must resolve to the digest release.json recorded
    assert '--repository "$DEV_SERVICE_REPOSITORY" --tag "$RELEASE"' in find
    assert '[ "$SVC_URI" = "$SVC_WANT" ]' in find and "TF_VAR_service_image_uri=" in find
    # main's tools resolve it, before the checkout of the release's commit
    assert find.index("SVC_WANT") < find.index("git checkout --quiet --detach")
    assert "git merge-base --is-ancestor" in find and "git checkout --quiet --detach" in find
    assert "--allow-destroy" not in text
    assert assert_every_apply_is_a_guarded_saved_plan(text) == ["tfplan", "tfplan-agui"]
    assert "smoke.py" in text
    assert "required reviewer" in text  # names the second approval, on the prod environment


@pytest.mark.parametrize(("name", "env"), [("deploy.yml", "dev"), ("promote.yml", "prod")])
def test_new_readers_are_let_into_the_warehouse_right_after_the_apply(name: str, env: str) -> None:
    """29 Dec 2026: the tower's new role could not read the warehouse until the next night's sales run."""
    steps = load(name)["jobs"][env]["steps"]
    runs = [str(step.get("run", "")) for step in steps]
    place = next(i for i, run in enumerate(runs) if '{"step":"grant"}' in run)
    apply = next(i for i, run in enumerate(runs) if run.strip().endswith("apply tfplan"))
    smoke = next(i for i, run in enumerate(runs) if "infra/smoke.py" in run)
    assert apply < place < smoke
    grant = runs[place]
    assert f"-chdir=infra/envs/{env} output -raw warehouse_function" in grant
    skip = grant.index('if [ -z "$FN" ]')
    assert skip < grant.index("exit 0") < grant.index("aws lambda invoke")       # no warehouse: nothing to do
    assert grant.index("set -o pipefail") < grant.index("| tee")
    assert "get('status') == 'granted'" in grant and not steps[place].get("continue-on-error")
    outputs = (INFRA / "envs" / env / "outputs.tf").read_text(encoding="utf-8")
    assert 'output "warehouse_function"' in outputs


def test_the_release_gate_stands_between_the_release_and_the_first_change_in_aws() -> None:
    """ADR-0057: it runs in the release's own commit, and nothing in prod is touched before it passed."""
    steps = load("promote.yml")["jobs"]["prod"]["steps"]
    runs = [str(step.get("run", "")) for step in steps]
    place = next(i for i, run in enumerate(runs) if "eval.release_gate" in run)
    find = next(i for i, run in enumerate(runs) if "git checkout --quiet --detach" in run)
    # document_index.py: "bucket" only prints a name; every other action writes
    touches_prod = re.compile(r"neptune_graph|document_index\.py (?!bucket --env dev)|terraform .*plan")
    changes = [i for i, run in enumerate(runs) if touches_prod.search(run)]
    assert find < place < min(changes)
    gate = runs[place]
    assert gate.index("set -o pipefail") < gate.index("| tee gate.txt")       # a refusal must stop the job
    assert not steps[place].get("continue-on-error") and "|| true" not in gate.split("python -m")[1]
    assert "--function-name aref-prod-chat" in gate and '--last "$LAST"' in gate
    assert "recorded-replies" in gate and "--max-usd 0.10" in gate
    assert "if [ ! -f eval/release_gate.py ]" in gate                         # an older release: the rollback
    index = gate.index("DOC_INDEX_BUCKET=$(python infra/document_index.py bucket --env dev)")
    assert index < gate.index("export DOC_INDEX_BUCKET") < gate.index("python -m eval.release_gate")


def test_the_gates_right_is_to_ask_the_products_text_models_only() -> None:
    (statement,) = render("release_gate_policy.json.tftpl")["Statement"]
    asked = {model.id for name in ("sales_chat", "investigation", "report", "demand_agent")
             for model in load_manifest(agent_folder(name)).models}
    named = {arn.split("foundation-model/")[1] for arn in statement["Resource"]}
    assert statement["Action"] == "bedrock:InvokeModel"
    assert named == {"google.gemma-3-12b-it", "deepseek.v3.2"}
    assert named < asked
    oidc = (INFRA / "bootstrap" / "oidc.tf").read_text(encoding="utf-8")
    assert "policy_arn = aws_iam_policy.deploy_release_gate.arn" in oidc


def deploy_role_may(action: str, resource: str) -> bool:
    """One of the deploy role's policies allows ``action`` on ``resource``, without a condition."""
    return any(statement["Effect"] == "Allow" and "Condition" not in statement
               and any(fnmatch(action, allowed) for allowed in as_list(statement["Action"]))
               and any(fnmatch(resource, allowed) for allowed in as_list(statement["Resource"]))
               for path in (INFRA / "bootstrap").glob("*_policy.json.tftpl")
               for statement in render(path.name)["Statement"])


def test_the_deploy_role_may_do_all_that_the_release_gate_does() -> None:
    """29 Dec 2026: the gate's document questions need more than the two text models. The embeddings model and
    dev's index are in the policies that fill that index in each deploy, so the gate's own stays small."""
    chat = load_manifest(agent_folder("sales_chat"))
    embedder = next(model.id for model in chat.models if "embed" in model.id)
    models = ["google.gemma-3-12b-it", "deepseek.v3.2", embedder]
    assert all(deploy_role_may("bedrock:InvokeModel", f"arn:aws:bedrock:ap-south-1::foundation-model/{model}")
               for model in models)
    module = (INFRA / "modules" / "app" / "doc_index.tf").read_text(encoding="utf-8")
    search = re.findall(r'"(s3vectors:\w+)"', module.split("doc_index_read")[1].split("]")[0])
    assert "s3vectors:QueryVectors" in search
    index = f"arn:aws:s3vectors:ap-south-1:{ACCOUNT}:bucket/aref-dev-vectors-{ACCOUNT}/index/docs-x"
    assert all(deploy_role_may(action, index) for action in search)
    dev, prod = (f"arn:aws:s3:::aref-{env}-artifacts-{ACCOUNT}" for env in ("dev", "prod"))
    files = [f"{dev}/recorded-replies/a.json", f"{dev}/releases/abc1234/scores.json",
             f"{dev}/releases/score_history.json", f"{prod}/releases/score_history.json"]
    assert all(deploy_role_may(action, file) for action in ("s3:GetObject", "s3:PutObject") for file in files)
    assert deploy_role_may("s3:ListBucket", dev)                   # a missing file is then "404", not "403"
    assert deploy_role_may("lambda:GetFunctionConfiguration",
                           f"arn:aws:lambda:ap-south-1:{ACCOUNT}:function:aref-prod-chat")


@pytest.mark.parametrize("name, job", [("deploy.yml", "dev"), ("promote.yml", "prod")])
def test_google_secrets_are_checked_before_the_plan(name: str, job: str) -> None:
    """ADR-0028: a missing Google secret must stop the run by name, never plan a quiet delete."""
    steps = load(name)["jobs"][job]["steps"]
    want = "Check the Google sign-in secrets are set"
    check = next(i for i, s in enumerate(steps) if s.get("name") == want)
    plan = next(i for i, s in enumerate(steps) if str(s.get("name", "")).startswith("Plan "))
    assert check < plan
    for secret in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"):
        assert steps[check]["env"][secret] == f"${{{{ secrets.{secret} }}}}"
        assert f'MISSING="$MISSING {secret}"' in steps[check]["run"]
        assert steps[plan]["env"][f"TF_VAR_{secret.lower()}"] == f"${{{{ secrets.{secret} }}}}"
    assert "exit 1" in steps[check]["run"]


def test_destroy_needs_the_typed_sentence_and_the_prod_environment() -> None:
    wf = load("destroy.yml")
    assert list(wf["on"]) == ["workflow_dispatch"]
    assert wf["jobs"]["destroy"]["environment"] == "prod" and wf["jobs"]["destroy"]["needs"] == "confirm"
    assert "destroy aref-prod" in (WORKFLOWS / "destroy.yml").read_text(encoding="utf-8")


# --- state, names and secrets in committed files -------------------------------------------------------


def test_each_environment_keeps_its_own_locked_state_in_s3() -> None:
    for env in ("dev", "prod"):
        main = (INFRA / "envs" / env / "main.tf").read_text(encoding="utf-8")
        assert f'key          = "aref/{env}/terraform.tfstate"' in main
        assert "use_lockfile = true" in main and 'required_version = ">= 1.11"' in main
        backend = main.split('backend "s3"')[1].split("}")[0]
        assert "bucket" not in backend  # given at init: the name holds the account id
        assert f'name            = "aref-{env}"' in main
    prod = (INFRA / "envs" / "prod" / "main.tf").read_text(encoding="utf-8")
    assert "pipeline_build_enabled    = false" in prod and "force_destroy   = var.allow_destroy" in prod


def test_no_account_id_in_committed_infra_or_workflows() -> None:
    fake = {"111122223333", "123456789012"}
    files = [*INFRA.glob("bootstrap/*"), *INFRA.glob("envs/*/*.tf"), *INFRA.glob("modules/app/**/*.tf*"),
             *INFRA.glob("modules/app/tests/*"), *WORKFLOWS.glob("*.yml"),
             *(ROOT / "docs").glob("adr/0026-*.md"), ROOT / "docs" / "runbooks" / "prod_and_deploys.md"]
    for f in files:
        skip = ("tfstate" in f.name or f.name == ".terraform.lock.hcl"
                or f.suffix not in (".tf", ".tftpl", ".hcl", ".yml", ".md"))  # text that is committed
        if f.is_file() and not skip and ".terraform" not in f.parts:
            found = set(re.findall(r"(?<![0-9])[0-9]{12}(?![0-9])", f.read_text(encoding="utf-8"))) - fake
            assert not found, f"{f.name} holds what looks like an account id: {found}"


# --- Google sign-in settings (ADR-0028) ------------------------------------------------------------

import google_tfvars  # noqa: E402

FAKE_ID = "1234-abc.apps.googleusercontent.com"
FAKE_SECRET = "test-secret-${not}-%{a}"   # made up; "${" must never become a template


def test_google_tfvars_writes_both_envs_and_prints_no_value(tmp_path: Path,
                                                            capsys: pytest.CaptureFixture) -> None:
    client = tmp_path / "google_client.json"
    client.write_text(json.dumps({"web": {"client_id": FAKE_ID, "client_secret": FAKE_SECRET,
                                          "redirect_uris": ["https://x/oauth2/idpresponse"]}}),
                      encoding="utf-8")
    targets = [tmp_path / "dev" / "google.auto.tfvars", tmp_path / "prod" / "google.auto.tfvars"]
    google_tfvars.write_all(client, targets)
    out = capsys.readouterr().out
    assert out.splitlines() == [f"wrote {t}" for t in targets]
    assert FAKE_ID not in out and "test-secret" not in out
    for t in targets:
        text = t.read_text(encoding="utf-8")
        assert f'google_client_id     = "{FAKE_ID}"' in text
        assert 'google_client_secret = "test-secret-$${not}-%%{a}"' in text


@pytest.mark.parametrize("bad, key", [({}, "web"), ({"installed": {}}, "web"),
                                      ({"web": {"client_id": "x"}}, "client_secret"),
                                      ({"web": {"client_id": "", "client_secret": "s3"}}, "client_id")])
def test_google_tfvars_refuses_a_wrong_file_without_echoing_it(tmp_path: Path, bad: dict, key: str) -> None:
    client = tmp_path / "google_client.json"
    client.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ValueError) as e:
        google_tfvars.write_all(client, [tmp_path / "out.tfvars"])
    assert key in str(e.value) and "s3" not in str(e.value)
    assert not (tmp_path / "out.tfvars").exists()


def test_google_settings_files_are_git_ignored() -> None:
    import shutil
    import subprocess
    git = shutil.which("git")
    if git is None or subprocess.run([git, "-C", str(ROOT), "rev-parse"], capture_output=True).returncode:
        pytest.skip("not inside a git work tree")
    for path in [*google_tfvars.TARGETS, google_tfvars.CLIENT]:
        rel = path.relative_to(ROOT).as_posix()
        r = subprocess.run([git, "-C", str(ROOT), "check-ignore", "-q", "--no-index", rel])
        assert r.returncode == 0, f"{rel} must be git-ignored: it holds the Google client secret"
