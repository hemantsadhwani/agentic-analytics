"""The web console's deploy (ADR-0031), offline: the site upload, the plan guard on the first
deploy that moves the site out of Terraform, the function URL's second permission, the smoke
test's stream reader, and the workflows' order of operations. No AWS call: S3, CloudFront and
Lambda are stubs; one test serves a real AG-UI stream from the service on a local port.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import socket
import sys
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
INFRA = ROOT / "infra"
APP = INFRA / "modules" / "app"
WORKFLOWS = ROOT / ".github" / "workflows"
sys.path.insert(0, str(INFRA))

import function_url_access  # noqa: E402
import plan_guard  # noqa: E402
import site_upload  # noqa: E402
import smoke  # noqa: E402

# --- the site upload -------------------------------------------------------------------------------


def _dist(tmp_path: Path, extra: dict[str, str] | None = None) -> Path:
    index = '<div id="root"></div><script type="module" src="/assets/index-AbC123.js"></script>'
    files = {"index.html": index,
             "assets/index-AbC123.js": "console.log(1)", "assets/index-DeF456.css": "body{}",
             "assets/Chat-XyZ789.js": "x", "privacy.html": "<h1>Privacy</h1>", "favicon.svg": "<svg/>",
             "report-frame.html": "<script>1</script>", **(extra or {})}
    root = tmp_path / "dist"
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


class FakeS3:
    def __init__(self, fail_on: str | None = None) -> None:
        self.puts: list[dict[str, Any]] = []
        self.fail_on = fail_on

    def put_object(self, **kw: Any) -> None:
        if kw["Key"] == self.fail_on:
            raise RuntimeError("network")
        self.puts.append(kw)

    def __getattr__(self, name: str) -> Any:       # any delete would land here
        raise AssertionError(f"the upload must never call s3.{name}")


class FakeCloudFront:
    def __init__(self) -> None:
        self.batches: list[dict[str, Any]] = []
        self.waited: list[str] = []

    def create_invalidation(self, DistributionId: str, InvalidationBatch: dict) -> dict:  # noqa: N803
        self.batches.append(InvalidationBatch)
        return {"Invalidation": {"Id": "I123"}}

    def get_waiter(self, name: str) -> Any:
        assert name == "invalidation_completed"
        cf = self

        class W:
            def wait(self, **kw: Any) -> None:
                cf.waited.append(kw["Id"])
        return W()


def test_assets_first_index_last_and_the_right_cache_rules(tmp_path: Path) -> None:
    puts = site_upload.plan(site_upload.read_dir(_dist(tmp_path)))
    keys = [p.key for p in puts]
    assert keys[-1] == "index.html"
    n_assets = sum(k.startswith("assets/") for k in keys)
    assert all(k.startswith("assets/") for k in keys[:n_assets]) and n_assets == 3
    assert keys[n_assets:-1] == ["favicon.svg", "privacy.html", "report-frame.html"]
    by = {p.key: p for p in puts}
    assert by["assets/index-AbC123.js"].cache_control == "public, max-age=31536000, immutable"
    assert all(by[k].cache_control == "no-cache" for k in ("index.html", "privacy.html", "report-frame.html"))
    assert by["assets/index-AbC123.js"].content_type == "text/javascript; charset=utf-8"
    assert by["index.html"].content_type == "text/html; charset=utf-8"
    assert by["favicon.svg"].content_type == "image/svg+xml"


def test_invalidates_the_root_files_only_never_the_hashed_assets(tmp_path: Path) -> None:
    paths = site_upload.invalidation_paths(site_upload.plan(site_upload.read_dir(_dist(tmp_path))))
    assert paths == ["/", "/favicon.svg", "/index.html", "/privacy.html", "/report-frame.html"]


def test_pack_is_reproducible_and_refuses_bad_builds(tmp_path: Path) -> None:
    dist = _dist(tmp_path)
    a, b = site_upload.pack(dist), site_upload.pack(dist)
    assert a == b                                          # same files, same bytes, same sha256
    with zipfile.ZipFile(io.BytesIO(a)) as z:
        assert z.namelist() == sorted(z.namelist())
        assert {i.date_time for i in z.infolist()} == {(1980, 1, 1, 0, 0, 0)}
    assert site_upload.unpack(a) == site_upload.read_dir(dist)
    (dist / "config.json").write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit, match="config.json"):
        site_upload.pack(dist)                             # Terraform's file, never in a build
    (dist / "config.json").unlink()
    (dist / "index.html").unlink()
    with pytest.raises(SystemExit, match="no index.html"):
        site_upload.pack(dist)


def test_upload_checks_the_sha256_before_anything_and_never_deletes(tmp_path: Path) -> None:
    out = tmp_path / "web.zip"
    assert site_upload.main(["pack", "--dist", str(_dist(tmp_path)), "--out", str(out)]) == 0
    sha = hashlib.sha256(out.read_bytes()).hexdigest()
    s3, cf = FakeS3(), FakeCloudFront()
    assert site_upload.main(["upload", "--zip", str(out), "--sha256", "0" * 64, "--bucket", "b",
                             "--distribution", "D"], s3=s3, cloudfront=cf) == 1
    assert s3.puts == [] and cf.batches == []              # wrong build: nothing uploaded
    summary = tmp_path / "summary.md"
    assert site_upload.main(["upload", "--zip", str(out), "--sha256", sha, "--bucket", "b",
                             "--distribution", "D", "--wait", "--summary", str(summary)],
                            s3=s3, cloudfront=cf) == 0
    assert [p["Key"] for p in s3.puts][-1] == "index.html" and len(s3.puts) == 7
    assert cf.batches[0]["Paths"]["Items"][0] == "/" and cf.waited == ["I123"]
    assert "invalidated" in summary.read_text(encoding="utf-8")


def test_a_failed_upload_leaves_the_old_index_html(tmp_path: Path) -> None:
    """Anything that fails before the last put leaves index.html untouched: the old page,
    whose own files are never deleted, keeps working."""
    puts = site_upload.plan(site_upload.read_dir(_dist(tmp_path)))
    s3 = FakeS3(fail_on="privacy.html")
    with pytest.raises(RuntimeError):
        site_upload.upload(s3, "b", puts)
    assert "index.html" not in [p["Key"] for p in s3.puts]


def test_a_folder_upload_skips_config_json(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """The by-hand path (e.g. the old infra/site for a page-only rollback) never overwrites
    the per-environment config.json Terraform writes."""
    dist = _dist(tmp_path, {"config.json": "{}"})
    puts = site_upload.plan(site_upload.read_dir(dist))
    assert "config.json" not in [p.key for p in puts] and "skipped config.json" in capsys.readouterr().out


def test_the_old_page_files_are_csp_clean() -> None:
    """The old page (infra/site) loads only its own CSS and scripts, so it still works under
    the strict policy in the window before index.html is replaced (and in a page-only rollback).
    The report preview (a srcdoc frame) is the one part the policy blocks."""
    html = (INFRA / "site" / "index.html").read_text(encoding="utf-8")
    scripts = re.findall(r"<script\b([^>]*)>([\s\S]*?)</script>", html)
    assert scripts and all('src="' in attrs and not body.strip() for attrs, body in scripts)
    assert not re.search(r"<style\b|\sstyle\s*=|\son[a-z]+\s*=", html)


# --- the plan guard on the first web deploy -------------------------------------------------------


def test_a_real_removed_block_plan_is_forget_and_passes(capsys: pytest.CaptureFixture) -> None:
    """tests/data/plan_removed_destroy_false.json is `terraform show -json` of a real plan
    (Terraform 1.9.8): two for_each objects in a child module leave state through
    `removed { lifecycle { destroy = false } }`. Terraform's action is "forget"."""
    fixture = ROOT / "tests" / "data" / "plan_removed_destroy_false.json"
    plan = json.loads(fixture.read_text(encoding="utf-8"))
    s = plan_guard.summarise(plan)
    assert s["forget"] == ['module.app.terraform_data.site["app.js"]',
                           'module.app.terraform_data.site["index.html"]']
    assert s["delete"] == [] and s["replace"] == []
    assert plan_guard.counts_line(s) == "Plan: 0 to add, 0 to change, 0 to destroy, 2 to forget."
    assert plan_guard.main([str(fixture)]) == 0
    assert "Forgotten (left in AWS" in capsys.readouterr().out


def _rc(addr: str, actions: list[str]) -> dict[str, Any]:
    return {"address": addr, "change": {"actions": actions}}


OLD_SITE = ["app.js", "index.html", "privacy.html", "style.css", "web.js"]


def test_the_first_web_deploy_plan_passes_and_lists_the_old_files(tmp_path: Path) -> None:
    """The first deploy's plan, as the module now makes it: the old site objects forgotten, the
    edge added, the distribution updated in place. No delete, no replace: the guard lets it
    through and names every forgotten file."""
    plan = {"resource_changes": [
        *[_rc(f'module.app.aws_s3_object.site["{f}"]', ["forget"]) for f in OLD_SITE],
        _rc("module.app.aws_cloudfront_function.site_paths", ["create"]),
        _rc("module.app.aws_cloudfront_response_headers_policy.site", ["create"]),
        _rc("module.app.aws_cloudfront_response_headers_policy.report_viewer", ["create"]),
        _rc("module.app.aws_lambda_function.agui[0]", ["create"]),
        _rc("module.app.aws_lambda_function_url.agui[0]", ["create"]),
        _rc("module.app.aws_lambda_permission.agui_url[0]", ["create"]),
        _rc("module.app.aws_cloudwatch_log_group.agui[0]", ["create"]),
        _rc("module.app.aws_iam_role_policy.agui_logs[0]", ["create"]),
        _rc("module.app.aws_cloudfront_distribution.site", ["update"]),
        _rc("module.app.aws_s3_object.site_config", ["no-op"]),
    ]}
    p = tmp_path / "plan.json"
    p.write_text(json.dumps(plan), encoding="utf-8")
    summary = tmp_path / "summary.md"
    assert plan_guard.main([str(p), "--summary", str(summary)]) == 0
    text = summary.read_text(encoding="utf-8")
    assert "Plan: 8 to add, 1 to change, 0 to destroy, 5 to forget." in text
    assert all(f'forget   module.app.aws_s3_object.site["{f}"]' in text for f in OLD_SITE)
    # the run after: the removed block is a no-op (nothing left to forget), the plan is clean
    p.write_text(json.dumps({"resource_changes": [_rc("module.app.aws_s3_object.site_config", ["no-op"])]}),
                 encoding="utf-8")
    assert plan_guard.main([str(p)]) == 0


def test_without_the_removed_block_the_same_change_would_be_stopped(tmp_path: Path) -> None:
    plan = {"resource_changes": [_rc(f'module.app.aws_s3_object.site["{f}"]', ["delete"]) for f in OLD_SITE]}
    p = tmp_path / "plan.json"
    p.write_text(json.dumps(plan), encoding="utf-8")
    assert plan_guard.main([str(p)]) == 1


def test_an_unknown_action_shape_that_deletes_is_a_delete() -> None:
    s = plan_guard.summarise({"resource_changes": [_rc("a.b", ["delete", "forget"])]})
    assert s["delete"] == ["a.b"]


def test_an_action_the_guard_does_not_know_stops_the_run(tmp_path: Path,
                                                         capsys: pytest.CaptureFixture) -> None:
    """Forget-then-create (a resource leaves Terraform and a new one is made beside it) deletes
    nothing, but nobody has read such a plan: the guard stops, and names the resource."""
    plan = {"resource_changes": [_rc("a.b", ["forget", "create"]), _rc("c.d", ["no-op"]),
                                 _rc("e.f", ["read"])]}
    s = plan_guard.summarise(plan)
    assert s["unknown"] == ["a.b ['forget', 'create']"] and not s["delete"]
    p = tmp_path / "plan.json"
    p.write_text(json.dumps(plan), encoding="utf-8")
    assert plan_guard.main([str(p)]) == 1
    assert "does not know" in capsys.readouterr().out


def test_the_module_forgets_the_site_objects_and_never_manages_them_again() -> None:
    site = (APP / "site.tf").read_text(encoding="utf-8")
    assert re.search(r"removed\s*\{\s*from\s*=\s*aws_s3_object\.site\s*"
                     r"lifecycle\s*\{\s*destroy\s*=\s*false", site)
    hcl = "\n".join(p.read_text(encoding="utf-8") for p in APP.glob("*.tf"))
    assert 'resource "aws_s3_object" "site"' not in hcl
    assert 'resource "aws_s3_object" "site_config"' in hcl          # config.json stays Terraform's
    assert "aws_lambda_provisioned_concurrency_config" not in hcl   # scale to zero: nothing provisioned


# --- the function URL's second permission ----------------------------------------------------------


URL_ST = {"Sid": "FunctionURLAllowPublicAccess", "Effect": "Allow", "Principal": "*",
          "Action": "lambda:InvokeFunctionUrl", "Resource": "arn:fn",
          "Condition": {"StringEquals": {"lambda:FunctionUrlAuthType": "NONE"}}}
INVOKE_ST = {"Sid": "FunctionURLInvokeAllowPublicAccess", "Effect": "Allow", "Principal": "*",
             "Action": "lambda:InvokeFunction", "Resource": "arn:fn",
             "Condition": {"Bool": {"lambda:InvokedViaFunctionUrl": "true"}}}


class FakeLambda:
    class exceptions:  # noqa: N801  the shape boto3 gives
        class ResourceNotFoundException(Exception):
            pass

    class meta:  # noqa: N801
        class service_model:  # noqa: N801
            @staticmethod
            def operation_model(name: str) -> Any:
                class Shape:
                    members = {"InvokedViaFunctionUrl": 1, "FunctionName": 1}

                class Op:
                    input_shape = Shape
                return Op

    def __init__(self, statements: list[dict] | None) -> None:
        self.statements = statements
        self.added: list[dict] = []

    def get_policy(self, FunctionName: str) -> dict:  # noqa: N803
        if self.statements is None:
            raise self.exceptions.ResourceNotFoundException()
        return {"Policy": json.dumps({"Version": "2012-10-17", "Statement": self.statements})}

    def add_permission(self, **kw: Any) -> None:
        self.added.append(kw)
        self.statements = (self.statements or []) + [INVOKE_ST]


def test_ensure_adds_the_url_only_invoke_statement_once() -> None:
    fake = FakeLambda([URL_ST])
    assert function_url_access.main(["check", "--function", "aref-dev-agui"], client=fake) == 1
    assert function_url_access.main(["ensure", "--function", "aref-dev-agui"], client=fake) == 0
    assert fake.added == [{"FunctionName": "aref-dev-agui",
                           "StatementId": "FunctionURLInvokeAllowPublicAccess",
                           "Action": "lambda:InvokeFunction", "Principal": "*",
                           "InvokedViaFunctionUrl": True}]
    assert function_url_access.main(["ensure", "--function", "aref-dev-agui"], client=fake) == 0
    assert len(fake.added) == 1                                     # idempotent
    assert function_url_access.main(["check", "--function", "aref-dev-agui"], client=fake) == 0


def test_check_refuses_an_invoke_open_to_everyone() -> None:
    open_invoke = {**INVOKE_ST, "Sid": "Open", "Condition": {}}
    assert function_url_access.problems({"Statement": [URL_ST, INVOKE_ST, open_invoke]}) == [
        "statement Open lets everyone invoke the function without the function URL"]
    assert len(function_url_access.problems(None)) == 2             # no policy at all


# --- the smoke test's stream reader ----------------------------------------------------------------


def test_stream_problems_tell_a_stream_from_a_buffered_reply() -> None:
    streamed = [(0.3, "RUN_STARTED"), (0.4, "STEP_STARTED"), (1.6, "STEP_FINISHED"), (5.3, ":keepalive"),
                (6.1, "STATE_SNAPSHOT"), (6.1, "RUN_FINISHED")]
    probs, timing = smoke.stream_problems(200, "text/event-stream", streamed)
    assert probs == [] and "first STEP_STARTED 0.40 s" in timing and "1 keep-alives" in timing
    buffered = [(6.10, "RUN_STARTED"), (6.10, "STEP_STARTED"), (6.11, "STEP_FINISHED"),
                (6.11, "STATE_SNAPSHOT"), (6.11, "RUN_FINISHED")]
    probs, _ = smoke.stream_problems(200, "text/event-stream", buffered)
    assert probs and "buffered" in probs[0]
    assert smoke.stream_problems(404, "application/json", [])[0] == [
        "POST /api/agui: HTTP 404 application/json"]


def test_csp_problems_compare_with_web_csp_json() -> None:
    csp = smoke.load_csp(ROOT / "web" / "csp.json")
    cognito = " https://x.auth.ap-south-1.amazoncognito.com"
    sent = "; ".join(d + (cognito if d.startswith("connect-src") else "")
                     for d in csp["app"])
    assert smoke.csp_problems(sent, csp["app"], "/") == []
    assert smoke.csp_problems(None, csp["app"], "/") == ["/: no Content-Security-Policy header"]
    weaker = sent.replace("script-src 'self'", "script-src 'self' 'unsafe-inline'")
    assert any("script-src 'self'" in p for p in smoke.csp_problems(weaker, csp["app"], "/"))
    assert smoke.csp_problems("; ".join(csp["viewer"]), csp["viewer"], "/report-frame.html") == []


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_read_agui_sees_steps_arrive_before_the_end_over_real_http(monkeypatch: pytest.MonkeyPatch) -> None:
    """The service's real AG-UI route on uvicorn, on this machine: the reader gets each event as
    it is written (not after the reply ends) and counts the keep-alives. This proves the reader
    and the service; CloudFront and the function URL are proved only by dev's smoke test."""
    uvicorn = pytest.importorskip("uvicorn")
    pytest.importorskip("ag_ui")
    from agentic_reporting import progress, service

    class SlowCore:
        def ask(self, payload: dict) -> tuple[int, dict]:
            for name in ("route", "query"):
                with progress.stage(name):
                    time.sleep(0.35)
            return 200, {"status": "refused", "text": "Not in the data."}

    monkeypatch.delenv("ORIGIN_SECRET", raising=False)
    monkeypatch.setattr(service, "KEEPALIVE_S", 0.1)
    app = service.create_app(get_app=lambda: SlowCore(), get_web=lambda: None, verifier=None)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        status, ctype, seen, _ = smoke.read_agui(f"http://127.0.0.1:{port}", "What were sales in 2013?", 20)
    finally:
        server.should_exit = True
        t.join(5)
    probs, timing = smoke.stream_problems(status, ctype, seen)
    assert probs == [], (probs, seen)
    first_step = next(at for at, e in seen if e == "STEP_STARTED")
    assert seen[-1][0] - first_step > 0.5 and any(e == ":keepalive" for _, e in seen), timing


# --- the workflows: build once, upload in order, promote the same files ----------------------------


def _load(name: str) -> dict[str, Any]:
    data = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))
    data["on"] = data.pop(True, data.get("on"))
    return data


def _index(steps: list[dict], needle: str) -> int:
    return next(i for i, s in enumerate(steps) if needle in str(s.get("run", "")) + str(s.get("name", "")))


def test_deploy_builds_the_page_once_before_aws_and_uploads_it_after_the_routes() -> None:
    wf = _load("deploy.yml")
    assert "web/**" in wf["on"]["push"]["paths"]
    build, dev = wf["jobs"]["build"]["steps"], wf["jobs"]["dev"]["steps"]
    web = _index(build, "npm run build --prefix web")
    login = next(i for i, s in enumerate(build) if "configure-aws-credentials" in str(s.get("uses", "")))
    assert web < login                                  # a failed page build changes nothing on AWS
    assert "site_upload.py pack --dist web/dist --out infra/build/web.zip" in build[web]["run"]
    assert wf["jobs"]["build"]["outputs"]["web_sha256"] == "${{ steps.web.outputs.sha256 }}"
    order = [_index(dev, x) for x in ("Apply dev", "function_url_access.py ensure", "Route the AG-UI paths",
                                      "site_upload.py upload", "smoke.py", "Release what dev just ran")]
    assert order == sorted(order), order
    upload = dev[_index(dev, "site_upload.py upload")]["run"]
    assert '--zip infra/build/web.zip --sha256 "$WEB_SHA256"' in upload and "--wait" in upload
    text = (WORKFLOWS / "deploy.yml").read_text(encoding="utf-8")
    assert "--paths '/*'" not in text                   # only "/" and the root files are invalidated
    assert "npm" not in dev[_index(dev, "site_upload.py upload")]["run"]
    release = dev[_index(dev, "Release what dev just ran")]["run"]
    assert '"$DEST/web.zip"' in release and '"$DEST/web.zip.sha256"' in release
    assert '"web_sha256": web' in release
    browser = dev[_index(dev, "Browser check of the real dev site")]
    assert browser["continue-on-error"] is True and "--project=real" in browser["run"]


def test_promote_uploads_the_release_web_zip_never_a_new_build() -> None:
    wf = _load("promote.yml")
    steps = wf["jobs"]["prod"]["steps"]
    text = (WORKFLOWS / "promote.yml").read_text(encoding="utf-8")
    assert "npm" not in text and "vite" not in text      # prod never builds the page
    find = steps[_index(steps, "Find the release")]["run"]
    assert "web_sha256" in find and "sha256sum -c web.zip.sha256" in find
    assert find.index("WEB_WANT=") < find.index("git checkout --quiet --detach")
    upload = steps[_index(steps, "site_upload.py upload")]["run"]
    assert '--zip infra/build/web.zip --sha256 "$WEB_SHA256"' in upload
    assert "--paths '/*'" in upload                       # a release from before ADR-0031: as before
    # a release from before ADR-0031 does not declare agui_origin_host: TF_VAR_, never -var
    assert "TF_VAR_agui_origin_host" in text and "-var \"agui_origin_host" not in text
    order = [_index(steps, x) for x in ("Apply prod", "function_url_access.py ensure",
                                        "Route the AG-UI paths", "site_upload.py upload", "Smoke test prod")]
    assert order == sorted(order), order


def test_ci_runs_the_web_checks() -> None:
    job = _load("ci.yml")["jobs"]["web"]
    runs = " | ".join(str(s.get("run", "")) for s in job["steps"])
    for cmd in ("npm ci", "npm run gen:check -- --strict", "npm run lint", "npx tsc --noEmit",
                "npx vitest run", "npm run build", "node --test ../infra/cloudfront/site_paths.test.mjs",
                "npx playwright test --project=mocked"):
        assert cmd in runs, cmd
    node = next(s for s in job["steps"] if "setup-node" in str(s.get("uses", "")))
    assert re.fullmatch(r"\d+\.\d+\.\d+", str(node["with"]["node-version"]))   # pinned exactly
