"""The dev cloud package, offline (ADR-0023): the S3 store cache, the pipeline Lambda's upload
order, the commit label, the forecast MCP server as a Lambda (driven by the real MCP client
over a mock HTTP transport, with SigV4 signing), the chat API's forecast route, and the zip's
read-side module list. No AWS call: S3 is a stub (or moto, if installed)."""

from __future__ import annotations

import ast
import importlib.util
import io
import json
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

import pytest
from forecast_fixtures import build_store
from test_forecast_chat import SCHEMA  # a warehouse with Bikes, Germany, ...

from forecasting import client as mcp_client
from forecasting import lambda_handler, mcp_lambda, pipeline
from forecasting.gate import GateDecision
from forecasting.remote_store import S3Object, StoreCache

ROOT = Path(__file__).resolve().parents[2]


# --- a stub S3 client: just the four calls the code makes -------------------------------------
class S3Error(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


class StubS3:
    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.calls: list[tuple[str, str]] = []
        self.put_args: list[dict[str, Any]] = []
        self.fail: dict[str, str] = {}          # call name -> error code to raise
        self.version = 0

    def put(self, key: str, data: bytes) -> None:
        self.version += 1
        self.objects[key] = (data, f'"etag-{self.version}"')

    def _get(self, op: str, key: str) -> tuple[bytes, str]:
        self.calls.append((op, key))
        if op in self.fail:
            raise S3Error(self.fail[op])
        if key not in self.objects:
            raise S3Error("404" if op == "head" else "NoSuchKey")
        return self.objects[key]

    def head_object(self, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803
        return {"ETag": self._get("head", Key)[1]}

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803
        data, etag = self._get("get", Key)
        return {"ETag": etag, "Body": io.BytesIO(data)}

    def put_object(self, Bucket: str, Key: str, Body: bytes, **kw: Any) -> dict[str, Any]:  # noqa: N803
        self.calls.append(("put", Key))
        self.put_args.append({"Key": Key, **kw})
        self.put(Key, Body)
        return {}


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


KEY = "forecast/forecast_store.sqlite"


def cache(tmp_path: Path, s3: Any, clock: Clock) -> StoreCache:
    return StoreCache(S3Object("bucket", KEY), tmp_path / "tmp" / "store.sqlite", client=s3,
                      check_seconds=300, clock=clock)


# --- the store cache --------------------------------------------------------------------------
def test_no_store_yet_means_none_and_no_download(tmp_path: Path) -> None:
    s3, clock = StubS3(), Clock()
    c = cache(tmp_path, s3, clock)
    assert c.current() is None
    assert s3.calls == [("head", KEY)] and c.status()["have_copy"] is False


def test_downloads_once_then_checks_at_most_every_few_minutes(tmp_path: Path) -> None:
    s3, clock = StubS3(), Clock()
    s3.put(KEY, b"run-1")
    c = cache(tmp_path, s3, clock)
    path = c.current()
    assert path is not None and path.read_bytes() == b"run-1"
    assert s3.calls == [("head", KEY), ("get", KEY)]
    clock.t += 299
    assert c.current() == path and len(s3.calls) == 2          # inside the window: no S3 call
    clock.t += 1
    assert c.current() == path and s3.calls[-1] == ("head", KEY)   # same ETag: no download
    s3.put(KEY, b"run-2")
    clock.t += 300
    assert c.current().read_bytes() == b"run-2" and c.downloads == 2
    assert not (path.parent / "store.sqlite.part").exists()


def test_s3_trouble_keeps_the_copy_it_has(tmp_path: Path) -> None:
    s3, clock = StubS3(), Clock()
    s3.put(KEY, b"run-1")
    c = cache(tmp_path, s3, clock)
    first = c.current()
    s3.fail["head"] = "AccessDenied"
    clock.t += 300
    assert c.current() == first and "AccessDenied" in c.status()["error"]
    s3.fail = {"get": "SlowDown"}
    s3.put(KEY, b"run-2")
    clock.t += 300
    assert c.current().read_bytes() == b"run-1" and "SlowDown" in c.status()["error"]


def test_a_removed_store_stops_forecasts(tmp_path: Path) -> None:
    s3, clock = StubS3(), Clock()
    s3.put(KEY, b"run-1")
    c = cache(tmp_path, s3, clock)
    assert c.current() is not None
    del s3.objects[KEY]
    clock.t += 300
    assert c.current() is None


def test_store_cache_against_moto(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    moto = pytest.importorskip("moto")
    boto3 = pytest.importorskip("boto3")
    for k, v in {"AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing",
                 "AWS_DEFAULT_REGION": "ap-south-1"}.items():
        monkeypatch.setenv(k, v)
    with moto.mock_aws():
        s3 = boto3.client("s3", region_name="ap-south-1")
        s3.create_bucket(Bucket="bucket",
                         CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
        clock = Clock()
        c = cache(tmp_path, s3, clock)
        assert c.current() is None                       # a real 404 from a HEAD
        s3.put_object(Bucket="bucket", Key=KEY, Body=b"run-1")
        clock.t += 300
        assert c.current().read_bytes() == b"run-1"
        s3.put_object(Bucket="bucket", Key=KEY, Body=b"run-2")
        clock.t += 300
        assert c.current().read_bytes() == b"run-2" and c.downloads == 2


# --- the pipeline Lambda ------------------------------------------------------------------------
def fake_run(db: Path, out: Path, options: pipeline.RunOptions) -> dict[str, Any]:
    assert db.read_bytes() == b"warehouse" and options.track and options.quiet
    for name in ("forecast_store.sqlite", "model_card.md", "mlflow.db", "manifest.json",
                 "backtest_metrics.csv"):
        (out / name).write_bytes(name.encode())
    return {"run": {"run_id": "r1", "trained_through": "2013-11", "git_commit": "abc1234",
                    "model_version": "3"},
            "decision": GateDecision("auto_arima", "lgbm_global", True, ["beat the bar"])}


@pytest.fixture
def pipeline_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("ARTIFACTS_BUCKET", "bucket")
    monkeypatch.setenv("WORK_DIR", str(tmp_path / "work"))
    for var in ("DATA_KEY", "FORECAST_PREFIX", "MLFLOW_TRACKING_URI"):
        monkeypatch.delenv(var, raising=False)
    return tmp_path / "work"


def test_pipeline_uploads_the_store_last(pipeline_env: Path) -> None:
    s3 = StubS3()
    s3.put("data/adventureworks.sqlite", b"warehouse")
    s3.put("forecast/mlflow.db", b"previous tracking db")
    out = lambda_handler.handler({"models": "all"}, client=s3, run=fake_run)
    puts = [k for op, k in s3.calls if op == "put"]
    assert puts == ["forecast/model_card.md", "forecast/manifest.json",
                    "forecast/backtest_metrics.csv", "forecast/mlflow.db",
                    "forecast/forecast_store.sqlite"]
    assert out["uploaded"] == puts and out["gate"]["champion"] == "auto_arima"
    assert out["run_id"] == "r1" and out["git_commit"] == "abc1234"
    assert all(a["Metadata"] == {"run-id": "r1"} for a in s3.put_args)
    assert ("get", "forecast/mlflow.db") in s3.calls        # tracking history restored first


def test_the_import_check_loads_the_pipeline_and_touches_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """``{"check": "imports"}`` (sent by every deploy): no settings read, no S3 call, no run."""
    for lib in ("statsforecast", "lightgbm", "mlforecast", "mlflow"):
        pytest.importorskip(lib)
    monkeypatch.delenv("ARTIFACTS_BUCKET", raising=False)       # a real run would stop here
    monkeypatch.setenv("GIT_COMMIT", "abc1234")

    def never(*_: object, **__: object) -> None:
        raise AssertionError("the import check ran the pipeline or reached S3")

    out = lambda_handler.handler({"check": "imports"}, client=never, run=never)
    assert out["ok"] is True and out["git_commit"] == "abc1234"
    assert {"forecasting.pipeline", "lightgbm", "statsforecast.models"} <= set(out["modules"])


APP_ARN = "arn:aws:sagemaker:ap-south-1:123456789012:mlflow-app/app-ABC123"


def test_pipeline_with_an_mlflow_app_skips_the_sqlite_file(pipeline_env: Path,
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    """MLFLOW_TRACKING_URI set: no GET and no PUT of mlflow.db, even if one is lying around."""
    monkeypatch.setenv("MLFLOW_TRACKING_URI", APP_ARN)
    s3 = StubS3()
    s3.put("data/adventureworks.sqlite", b"warehouse")
    s3.put("forecast/mlflow.db", b"previous tracking db")
    out = lambda_handler.handler({}, client=s3, run=fake_run)    # fake_run writes mlflow.db too
    assert ("get", "forecast/mlflow.db") not in s3.calls
    assert out["uploaded"] == ["forecast/model_card.md", "forecast/manifest.json",
                               "forecast/backtest_metrics.csv", "forecast/forecast_store.sqlite"]


def test_an_app_arn_points_mlflow_at_the_app(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """registry.connect with an ARN: tracking and registry URIs are the ARN, the experiment is
    made without a local artifact folder, and the sagemaker-mlflow plugin turns the ARN into
    the App's HTTPS address. Offline: the two calls that would reach the App are stubbed."""
    mlflow = pytest.importorskip("mlflow")
    pytest.importorskip("sagemaker_mlflow")
    from mlflow.tracking._model_registry.utils import _get_store as registry_store
    from mlflow.tracking._tracking_service.utils import _get_store as tracking_store

    from forecasting import registry
    for k, v in {"AWS_ACCESS_KEY_ID": "test", "AWS_SECRET_ACCESS_KEY": "test",
                 "AWS_DEFAULT_REGION": "ap-south-1", "MLFLOW_TRACKING_URI": APP_ARN}.items():
        monkeypatch.setenv(k, v)
    made: list[tuple[Any, ...]] = []
    monkeypatch.setattr(registry.mlflow, "get_experiment_by_name", lambda name: None)
    monkeypatch.setattr(registry.mlflow, "create_experiment",
                        lambda *a, **k: made.append((a, k)) or "7")
    try:
        assert registry.connect(tmp_path) == "7"
        assert made == [(("demand-forecast",), {})]               # no artifact_location
        assert mlflow.get_tracking_uri() == APP_ARN == mlflow.get_registry_uri()
        assert not (tmp_path / "mlflow.db").exists()
        for store in (tracking_store(APP_ARN), registry_store(APP_ARN)):
            assert type(store).__module__.startswith("sagemaker_mlflow.")
            assert store.get_host_creds().host == "https://mlflow.sagemaker.ap-south-1.app.aws"
    finally:
        mlflow.set_tracking_uri(None)
        mlflow.set_registry_uri(None)


def test_pipeline_without_a_warehouse_stops_before_running(pipeline_env: Path) -> None:
    with pytest.raises(RuntimeError, match="no warehouse"):
        lambda_handler.handler({}, client=StubS3(), run=fake_run)


def test_pipeline_refuses_to_upload_without_a_store(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="no store"):
        lambda_handler.upload_outputs(StubS3(), tmp_path, lambda_handler.S3Folder("bucket", "forecast/"),
                                      "r1")


# --- the commit label ----------------------------------------------------------------------------
def test_commit_label_falls_back_to_the_build_arg(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_git(*a: Any, **k: Any) -> Any:
        raise OSError("git not installed")
    monkeypatch.setattr(subprocess, "run", no_git)
    monkeypatch.delenv("GIT_COMMIT", raising=False)
    assert pipeline.git_commit() == "unknown"
    monkeypatch.setenv("GIT_COMMIT", "abc1234")
    assert pipeline.git_commit() == "abc1234"


# --- the forecast MCP server as a Lambda, through the real MCP client -------------------------------
@pytest.fixture(scope="module")
def fstore(tmp_path_factory: pytest.TempPathFactory) -> str:
    return str(build_store(tmp_path_factory.mktemp("cloud") / "store.sqlite"))


def to_event(request: Any) -> dict[str, Any]:
    """An httpx2 request as the function URL event Lambda would deliver."""
    return {"rawPath": request.url.path, "rawQueryString": request.url.query.decode(),
            "headers": {k.lower(): v for k, v in request.headers.items()},
            "requestContext": {"http": {"method": request.method, "sourceIp": "10.0.0.1"}},
            "body": request.content.decode("utf-8"), "isBase64Encoded": False}


@pytest.fixture
def mcp_over_lambda(fstore: str, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """``transport="http"`` + IAM auth, with the HTTP hop replaced by a direct call to the
    Lambda's ``handle``. Returns the events the 'Lambda' received."""
    import httpx2
    from botocore.credentials import Credentials
    seen: list[dict[str, Any]] = []

    async def lambda_url(request: Any) -> Any:
        event = to_event(request)
        seen.append(event)
        resp = await mcp_lambda.handle(event, fstore)
        return httpx2.Response(resp["statusCode"], headers=resp["headers"],
                               content=resp["body"].encode())

    def fake_client(auth: Any = None) -> Any:
        auth.credentials = Credentials("AKIDEXAMPLE", "secret")       # never real credentials
        return httpx2.AsyncClient(auth=auth, transport=httpx2.MockTransport(lambda_url))

    monkeypatch.setattr(mcp_client, "http_client", fake_client)
    monkeypatch.setenv("FORECAST_MCP_URL", "https://abc.lambda-url.ap-south-1.on.aws/mcp")
    monkeypatch.setenv("FORECAST_MCP_AUTH", "iam")
    return seen


def test_mcp_lambda_lists_and_calls_tools_for_the_real_client(mcp_over_lambda: list, fstore: str) -> None:
    tools = mcp_client.list_tools(transport="http")
    assert [t["name"] for t in tools] == list(mcp_client.contracts.TOOLS)
    remote = mcp_client.call_tool("get_forecast", {"level": "category", "horizon_months": 2},
                                  transport="http")
    local = mcp_client.call_tool("get_forecast", {"level": "category", "horizon_months": 2},
                                 store=fstore)
    assert remote == local and remote["status"] == "ok" and remote["rows"]
    assert mcp_over_lambda and all(
        e["headers"]["authorization"].startswith("AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/")
        and "/ap-south-1/lambda/aws4_request" in e["headers"]["authorization"]
        for e in mcp_over_lambda)


def test_mcp_lambda_refusal_and_missing_store(mcp_over_lambda: list, tmp_path: Path) -> None:
    table = mcp_client.call_tool("get_forecast", {"level": "category", "category": "Atlas"},
                                 transport="http")
    assert table["status"] == "unknown_series" and table["rows"] == []
    import anyio
    event = {"rawPath": "/mcp", "headers": {"content-type": "application/json",
                                            "accept": "application/json"},
             "requestContext": {"http": {"method": "POST"}},
             "body": json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                 "params": {"name": "list_series", "arguments": {}}})}
    resp = anyio.run(mcp_lambda.handle, event, str(tmp_path / "none.sqlite"))
    assert resp["statusCode"] == 200 and "no forecast store" in resp["body"]
    assert anyio.run(mcp_lambda.handle, {**event, "rawPath": "/other"}, None)["statusCode"] == 404


# --- the chat API's forecast route ---------------------------------------------------------------
@pytest.fixture
def db(tmp_path: Path) -> Path:
    p = tmp_path / "aw.sqlite"
    conn = sqlite3.connect(p)
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()
    return p


class FixedStore:
    def __init__(self, path: str | None) -> None:
        self.path = path

    def current(self) -> Path | None:
        return Path(self.path) if self.path else None

    def status(self) -> dict[str, Any]:
        return {"have_copy": bool(self.path)}


def app(db: Path, tmp_path: Path, store: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    from agentic_reporting.agents.sales_chat import chat
    from agentic_reporting.api.cloud_api import CloudApp
    # this small warehouse has no product descriptions: the documents route is off here
    monkeypatch.setattr(chat, "documents_for", lambda *a, **k: None)
    from agentic_reporting.api.demo_api import DemoSetup, MemoryBudget
    a = CloudApp(DemoSetup(db, "fake", "fake", MemoryBudget(10, 1.0)), store=store)
    from agentic_reporting.core.providers.fake import FakeToolPicker
    a.sql_p = FakeToolPicker()        # the offline picker; Bedrock picks natively in the cloud
    return a


def event(method: str, path: str, body: dict | None = None) -> dict:
    return {"rawPath": path, "requestContext": {"http": {"method": method}}, "headers": {},
            "body": json.dumps(body) if body is not None else None}


def test_cloud_api_answers_a_forecast_from_the_store(db: Path, tmp_path: Path, fstore: str,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    from agentic_reporting.api import cloud_api
    monkeypatch.delenv("ORIGIN_SECRET", raising=False)
    monkeypatch.setattr(cloud_api, "_APP", app(db, tmp_path, FixedStore(fstore), monkeypatch))
    r = cloud_api.lambda_handler(event("POST", "/api/ask",
                                       {"question": "What is the forecast for Bikes next quarter?"}))
    a = json.loads(r["body"])
    assert r["statusCode"] == 200 and a["route"] == "forecast" and a["status"] == "answered"
    assert "p50" in a["columns"] and a["forecast_meta"]["run_id"]
    h = json.loads(cloud_api.lambda_handler(event("GET", "/api/health"))["body"])
    assert h["forecast_store"] == {"have_copy": True}


def test_cloud_api_without_a_store_says_unavailable(db: Path, tmp_path: Path,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    from agentic_reporting.agents.sales_chat.forecast_chat import NOT_SET_UP
    from agentic_reporting.api import cloud_api
    monkeypatch.delenv("ORIGIN_SECRET", raising=False)
    monkeypatch.setattr(cloud_api, "_APP", app(db, tmp_path, FixedStore(None), monkeypatch))
    a = json.loads(cloud_api.lambda_handler(event(
        "POST", "/api/ask", {"question": "What is the forecast for Bikes next quarter?"}))["body"])
    assert a["status"] == "unavailable" and a["text"] == NOT_SET_UP


# --- the zip's read side is closed: no pipeline module sneaks in ---------------------------------
def test_read_side_imports_only_read_side_modules() -> None:
    path = ROOT / "infra" / "build_chat_lambda.py"
    spec = importlib.util.spec_from_file_location("build_chat_lambda", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    allowed = {n.removesuffix(".py") for n in mod.READ_SIDE}
    for name in mod.READ_SIDE:
        tree = ast.parse((ROOT / "forecasting" / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("forecasting"):
                used = {a.name for a in node.names} if node.module == "forecasting" else {
                    node.module.split(".")[1]}
                assert used <= allowed, f"{name} imports forecasting.{used - allowed}"


def test_the_zip_and_the_image_hold_every_agents_card(tmp_path: Path) -> None:
    """The demand agent's code is deployed on its own. Without its agent.yaml its card would be missing, and
    without its prompts the improvement team could not diagnose it."""
    from agentic_reporting.core.agent_manifest import load_manifest
    path = ROOT / "infra" / "build_chat_lambda.py"
    spec = importlib.util.spec_from_file_location("build_chat_lambda", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.copy_separate_agents(tmp_path)
    packed = {file.name for file in (tmp_path / "demand_agent").rglob("*") if file.is_file()}
    assert packed == {"agent.yaml", "note.md"}
    assert load_manifest(tmp_path / "demand_agent").name == "demand_agent"


def test_the_product_imports_only_read_side_forecasting_modules() -> None:
    """The deployed image and the chat zip hold only ``READ_SIDE`` of ``forecasting/``. A product
    module that imports any other forecasting module works on a laptop (the whole folder is
    there) and fails in the cloud with ImportError: dev, 16 Dec 2026, ``forecasting.config``
    imported by the investigation's forecast check."""
    path = ROOT / "infra" / "build_chat_lambda.py"
    spec = importlib.util.spec_from_file_location("build_chat_lambda", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    allowed = {n.removesuffix(".py") for n in mod.READ_SIDE} - {"__init__"}
    bad: list[str] = []
    for file in sorted((ROOT / "agentic_reporting").rglob("*.py")):
        tree = ast.parse(file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            used: set[str] = set()
            if isinstance(node, ast.ImportFrom) and node.module and (
                    node.module == "forecasting" or node.module.startswith("forecasting.")):
                used = ({a.name for a in node.names} if node.module == "forecasting"
                        else {node.module.split(".")[1]})
            elif isinstance(node, ast.Import):
                used = {a.name.split(".")[1] for a in node.names
                        if a.name.startswith("forecasting.")}
            for u in sorted(used - allowed):
                bad.append(f"{file.relative_to(ROOT).as_posix()}:{node.lineno} forecasting.{u}")
    assert not bad, f"not in the deployed read side (infra/build_chat_lambda.READ_SIDE): {bad}"
