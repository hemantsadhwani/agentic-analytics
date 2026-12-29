"""The signed-in web API (ADR-0025), offline: hand-built API Gateway v2 events with JWT claims.

What is proved here:

* who you are comes only from the token's claims (the exact shape API Gateway sends: every
  claim a string, ``cognito:groups`` as ``"[approver analyst]"``); a garbled groups claim gives
  no role; an ID token or no claims gives 401;
* isolation end to end through the handler: user B cannot read A's thread, cannot continue
  it, and a forged ``"user"`` field in the body is ignored;
* the report flow with a stub invoker: run -> queued -> the worker runs to the gate -> the
  page reads the preview -> a non-approver is refused (403) -> four-eyes -> an approver
  publishes -> the audit row names the token's user;
* DynamoDB and S3 are ``moto`` (in-process fakes of AWS). No network, no real AWS call.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("langgraph")
moto = pytest.importorskip("moto", reason="moto not installed (pip install -e '.[dev]')")

from session_helpers import Q_CANADA, book_sql, make_db  # noqa: E402
from test_skills import make_skill  # noqa: E402

from agentic_reporting.agents.sales_chat.session import NO_THREAD  # noqa: E402
from agentic_reporting.api import web_api  # noqa: E402
from agentic_reporting.core import audit  # noqa: E402
from agentic_reporting.core.identity import NotSignedIn, groups_from_claim, user_from_claims  # noqa: E402
from agentic_reporting.core.providers.fake import FactsFakeProvider  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
ISSUER = "https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_TEST"
ASHA_SUB = "51e3bd2a-0001-7000-a000-000000000001"     # approver
BEA_SUB = "51e3bd2a-0002-7000-a000-000000000002"      # approver
RAVI_SUB = "51e3bd2a-0003-7000-a000-000000000003"     # signed in, no role


def claims(sub: str, username: str, groups: str | None = None, **extra: str) -> dict[str, str]:
    """Claims as API Gateway's JWT authorizer passes them to Lambda: an access token from the
    Cognito hosted UI, every value a string, the groups list flattened to "[a b]"."""
    c = {"sub": sub, "iss": ISSUER, "client_id": "testclient123", "origin_jti": "o-1",
         "event_id": "e-1", "token_use": "access", "scope": "openid email",
         "auth_time": "1764900000", "exp": "1764903600", "iat": "1764900000", "jti": "j-1",
         "username": username, "version": "2"}
    if groups is not None:
        c["cognito:groups"] = groups
    return {**c, **extra}


ASHA = claims(ASHA_SUB, "asha", "[approver]")
BEA = claims(BEA_SUB, "bea", "[analyst approver]")
RAVI = claims(RAVI_SUB, "ravi")


def event(method: str, path: str, body: Any = None, who: dict | None = ASHA,
          headers: dict | None = None) -> dict[str, Any]:
    """A payload-2.0 event as API Gateway builds it for a route with a JWT authorizer."""
    ctx: dict[str, Any] = {"http": {"method": method, "path": path}, "routeKey": f"{method} {path}",
                           "stage": "$default"}
    if who is not None:
        ctx["authorizer"] = {"jwt": {"claims": who, "scopes": None}}
    return {"version": "2.0", "routeKey": f"{method} {path}", "rawPath": path,
            "headers": headers or {"content-type": "application/json"}, "requestContext": ctx,
            "body": json.dumps(body) if body is not None else None, "isBase64Encoded": False}


# --- identity from the token only ------------------------------------------------------------

@pytest.mark.parametrize("value, want", [
    ("[approver]", ["approver"]),                       # the shape API Gateway sends
    ("[analyst approver]", ["analyst", "approver"]),
    ('["approver", "analyst"]', ["approver", "analyst"]),
    (["approver"], ["approver"]),                       # a real list (a test or another proxy)
    ("approver,analyst", ["approver", "analyst"]),
    ("[]", []), ("", []), ("[", ["["]), (None, []), (5, []), ({"a": 1}, []),
])
def test_groups_claim_shapes(value, want):
    assert groups_from_claim(value) == want


def test_user_from_claims_uses_sub_and_known_groups_only():
    u = user_from_claims(BEA)
    assert (u.user_id, u.roles, u.name) == (BEA_SUB, frozenset({"approver"}), "bea")
    assert user_from_claims(RAVI).roles == frozenset()
    for garbled in ("[approver", "approver]x", "[admin]", "[Approver]", "{approver}"):
        assert not user_from_claims({**RAVI, "cognito:groups": garbled}).has_role("approver")


@pytest.mark.parametrize("bad", [
    None, "token", {}, {**ASHA, "token_use": "id"}, {k: v for k, v in ASHA.items() if k != "sub"},
    {**ASHA, "sub": "a:b"}, {**ASHA, "sub": ""}, {**ASHA, "sub": 7},
])
def test_no_usable_identity_is_not_signed_in(bad):
    with pytest.raises(NotSignedIn):
        user_from_claims(bad)


# --- the app and the stores ------------------------------------------------------------------

@pytest.fixture
def aws(monkeypatch):
    for var in ("AWS_PROFILE", "AWS_SESSION_TOKEN", "AWS_SECURITY_TOKEN", "ORIGIN_SECRET",
                "AUTH_ISSUER", "AUTH_CLIENT_ID", "REPORT_FOUR_EYES"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with moto.mock_aws():
        import boto3

        from agentic_reporting.core.store.dynamodb import table_definition
        boto3.client("dynamodb").create_table(**table_definition("state"))
        boto3.client("s3").create_bucket(Bucket="arts")
        yield


@pytest.fixture
def chat_app(tmp_path, monkeypatch):
    """The cloud chat app, offline: the fake SQL writer that knows the session questions."""
    from agentic_reporting.agents.sales_chat import chat
    from agentic_reporting.api.cloud_api import CloudApp
    from agentic_reporting.api.demo_api import DemoSetup, MemoryBudget
    monkeypatch.setattr(chat, "documents_for", lambda *a, **k: None)
    app = CloudApp(DemoSetup(make_db(tmp_path), "fake", "fake", MemoryBudget(100, 1.0)))
    app.sql_p, app.ans_p = book_sql(), FactsFakeProvider()
    return app


class StubInvoker:
    """Stands in for the async Lambda invoke: records the payloads, or fails on purpose."""

    def __init__(self, fail: bool = False) -> None:
        self.calls: list[dict] = []
        self.fail = fail

    def __call__(self, payload: dict) -> None:
        if self.fail:
            raise RuntimeError("throttled")
        self.calls.append(payload)


def make_web(tmp_path: Path, checkpointer: Any = None, *, invoke: Any = None, userinfo: Any = None,
             runs_per_user: int = 3, runs_per_day: int = 20) -> web_api.Web:
    from langgraph.checkpoint.memory import InMemorySaver

    from agentic_reporting.core.blobs import S3Blobs
    from agentic_reporting.core.store.dynamodb import DynamoStore
    skills = tmp_path / "skills"
    if not (skills / "tiny-report").is_dir():
        make_skill(skills)
    stores = web_api.WebStores(DynamoStore("state"), checkpointer or InMemorySaver(),
                               S3Blobs("arts", "reports"), blob_url="s3://arts/reports",
                               store_url="dynamodb://state")
    settings = web_api.WebSettings(skills_root=skills, runs_per_user=runs_per_user,
                                   runs_per_day=runs_per_day)
    return web_api.Web(stores, invoke or StubInvoker(), settings, userinfo=userinfo)


@pytest.fixture
def web(tmp_path, aws):
    return make_web(tmp_path)


def call(web: web_api.Web, app: Any, *args: Any, **kw: Any) -> tuple[int, Any]:
    r = web_api.handle(event(*args, **kw), lambda: app, web)
    return r["statusCode"], json.loads(r["body"])


# --- the guards in front of every route --------------------------------------------------------

def test_no_claims_or_an_id_token_gets_401(web, chat_app):
    for who in (None, {**ASHA, "token_use": "id"}):
        code, body = call(web, chat_app, "GET", "/api/me/threads", who=who)
        assert code == 401 and body["error"] == "not_signed_in"


def test_claims_from_another_issuer_or_client_get_401(web, chat_app, monkeypatch):
    monkeypatch.setenv("AUTH_ISSUER", ISSUER)
    monkeypatch.setenv("AUTH_CLIENT_ID", "testclient123")
    assert call(web, chat_app, "GET", "/api/me/threads")[0] == 200
    assert call(web, chat_app, "GET", "/api/me/threads", who={**ASHA, "iss": ISSUER + "X"})[0] == 401
    assert call(web, chat_app, "GET", "/api/me/threads", who={**ASHA, "client_id": "other"})[0] == 401


def test_the_cloudfront_secret_is_checked_first(web, chat_app, monkeypatch):
    monkeypatch.setenv("ORIGIN_SECRET", "s3cret")
    assert call(web, chat_app, "GET", "/api/me/threads")[0] == 403
    assert call(web, chat_app, "GET", "/api/me/threads",
                headers={"x-origin-verify": "s3cret"})[0] == 200


def test_signed_in_paths_are_routed_before_the_public_ask(web, chat_app, monkeypatch):
    from agentic_reporting.api import cloud_api
    assert web_api.is_web_path("/api/me/ask") and web_api.is_web_path("/api/reports")
    assert not web_api.is_web_path("/api/ask") and not web_api.is_web_path("/api/health")
    monkeypatch.setattr(cloud_api, "_APP", chat_app)
    monkeypatch.setattr(web_api, "_WEB", web)
    r = cloud_api.lambda_handler(event("POST", "/api/me/ask", {"message": Q_CANADA}, who=None))
    assert r["statusCode"] == 401                         # not the public /api/ask
    r = cloud_api.lambda_handler(event("POST", "/api/me/ask", {"message": Q_CANADA}))
    assert r["statusCode"] == 200 and json.loads(r["body"])["thread"]


def test_bad_input_and_unknown_routes(web, chat_app):
    assert call(web, chat_app, "POST", "/api/me/ask", {"message": ""})[0] == 400
    assert call(web, chat_app, "POST", "/api/me/ask", {"message": "x" * 301})[0] == 400
    assert call(web, chat_app, "POST", "/api/me/ask", {"message": "hi", "thread": 5})[0] == 400
    assert call(web, chat_app, "POST", "/api/me/ask", ["not", "an", "object"])[0] == 400
    assert call(web, chat_app, "POST", "/api/me/ask", {"message": "x" * 5000})[0] == 400
    assert call(web, chat_app, "GET", "/api/me/nothing")[0] == 404
    chat_app.enabled = False
    assert call(web, chat_app, "POST", "/api/me/ask", {"message": Q_CANADA})[0] == 503


# --- chat: threads, follow-ups, memory, isolation ---------------------------------------------

def test_ask_follow_up_and_read_your_thread(web, chat_app):
    code, t1 = call(web, chat_app, "POST", "/api/me/ask", {"message": Q_CANADA})
    assert code == 200 and t1["answer"]["status"] == "answered" and t1["read_as"] is None
    code, t2 = call(web, chat_app, "POST", "/api/me/ask", {"message": "and France?",
                                                            "thread": t1["thread"]})
    want = "What were internet sales in France in 2013?"
    assert (t2["thread"], t2["turn"], t2["read_as"]) == (t1["thread"], 2, want)
    assert t2["answer"]["assumptions"][0] == f'Read as: "{want}"' and t2["rewrites"]
    code, listed = call(web, chat_app, "GET", "/api/me/threads")
    assert [t["id"] for t in listed["threads"]] == [t1["thread"]]
    code, shown = call(web, chat_app, "GET", f"/api/me/threads/{t1['thread']}")
    assert code == 200 and [t["standalone"] for t in shown["turns"]] == [Q_CANADA, want]


def test_another_user_cannot_read_or_continue_your_thread(web, chat_app):
    _, t1 = call(web, chat_app, "POST", "/api/me/ask", {"message": Q_CANADA})
    theirs = call(web, chat_app, "GET", f"/api/me/threads/{t1['thread']}", who=RAVI)
    made_up = call(web, chat_app, "GET", f"/api/me/threads/{'0' * 32}", who=RAVI)
    assert theirs == made_up and theirs[0] == 404            # the same answer: nothing to probe
    code, cont = call(web, chat_app, "POST", "/api/me/ask",
                      {"message": "and France?", "thread": t1["thread"]}, who=RAVI)
    assert cont["answer"]["status"] == "refused" and cont["answer"]["text"] == NO_THREAD
    assert call(web, chat_app, "GET", "/api/me/threads", who=RAVI)[1]["threads"] == []


def test_a_forged_user_field_in_the_body_is_ignored(web, chat_app):
    code, t = call(web, chat_app, "POST", "/api/me/ask",
                   {"message": Q_CANADA, "user": ASHA_SUB, "user_id": ASHA_SUB,
                    "roles": ["approver"]}, who=RAVI)
    assert code == 200
    assert [x["id"] for x in call(web, chat_app, "GET", "/api/me/threads", who=RAVI)[1]["threads"]] \
        == [t["thread"]]
    assert call(web, chat_app, "GET", "/api/me/threads")[1]["threads"] == []    # asha has none


def test_memory_is_per_user(web, chat_app):
    _, t = call(web, chat_app, "POST", "/api/me/ask",
                {"message": "remember that MB38 means Mountain-200 Black, 38"})
    assert t["answer"]["route"] == "memory"
    code, mine = call(web, chat_app, "GET", "/api/me/memory")
    assert code == 200 and [x["phrase"] for x in mine["terms"]] == ["MB38"]
    assert "Saved terms:" in mine["text"]
    assert call(web, chat_app, "GET", "/api/me/memory", who=RAVI)[1]["terms"] == []


# --- reports: run, the worker, the gate --------------------------------------------------------

def run_to_gate(web, app, db, who=ASHA) -> str:
    code, row = call(web, app, "POST", "/api/reports/run", {"skill": "tiny-report"}, who=who)
    assert code == 202 and row["status"] == "queued"
    assert web.invoke.calls[-1] == {"thread": row["thread"]}     # only the id travels
    done = web_api.run_report(row["thread"], web, db=db, provider=FactsFakeProvider())
    assert done["status"] == "paused", done
    return row["thread"]


def test_the_whole_report_flow(web, chat_app, sales_db, monkeypatch):
    monkeypatch.setenv("REPORT_FOUR_EYES", "1")
    t = run_to_gate(web, chat_app, sales_db)
    code, listed = call(web, chat_app, "GET", "/api/reports", who=RAVI)
    assert [r["thread"] for r in listed["reports"]] == [t] and listed["reports"][0]["status"] == "paused"
    assert listed["skills"] == ["tiny-report"] and listed["you"]["roles"] == []
    code, one = call(web, chat_app, "GET", f"/api/reports/{t}", who=RAVI)
    assert code == 200 and "<html" in one["html"].lower() and one["summary"]["numbers_checked"] > 0
    assert one["preview"] == f"previews/{t}.html"

    # not an approver: refused, nothing changes (a forged body does not help)
    code, out = call(web, chat_app, "POST", f"/api/reports/{t}/decision",
                     {"decision": "approve", "user": ASHA_SUB, "roles": ["approver"]}, who=RAVI)
    assert code == 403 and "'approver' role" in out["message"]
    # four-eyes: asha started it, so asha may not approve it
    code, out = call(web, chat_app, "POST", f"/api/reports/{t}/decision", {"decision": "approve"})
    assert code == 403 and "four-eyes" in out["message"]
    assert audit.find(web.store, t) is None
    # another approver publishes
    code, row = call(web, chat_app, "POST", f"/api/reports/{t}/decision",
                     {"decision": "approve", "note": "totals checked"}, who=BEA)
    assert code == 200 and row["status"] == "approved" and row["decided_by"] == BEA_SUB
    assert row["report"] == f"reports/tiny-report/{t}.html"
    a = audit.find(web.store, t)
    assert (a["started_by"], a["decided_by"], a["note"]) == (ASHA_SUB, BEA_SUB, "totals checked")
    assert a["published_path"] == f"s3://arts/reports/reports/tiny-report/{t}.md"
    code, one = call(web, chat_app, "GET", f"/api/reports/{t}")
    assert one["status"] == "approved"                     # the page now shows the published report
    assert one["html"] == web.blobs.get(f"reports/tiny-report/{t}.html").decode("utf-8")
    assert call(web, chat_app, "POST", f"/api/reports/{t}/decision", {"decision": "reject"},
                who=BEA)[0] == 409


def test_report_input_and_not_found(web, chat_app):
    assert call(web, chat_app, "POST", "/api/reports/run", {"skill": "../specs"})[0] == 400
    assert call(web, chat_app, "POST", "/api/reports/run", {})[0] == 400
    assert call(web, chat_app, "GET", "/api/reports/nope")[0] == 404
    assert call(web, chat_app, "GET", "/api/reports/a%23b")[0] == 404
    assert call(web, chat_app, "POST", "/api/reports/nope/decision", {"decision": "approve"})[0] == 404
    assert call(web, chat_app, "POST", "/api/reports/nope/decision", {"decision": "publish"})[0] == 400


def test_daily_report_caps(tmp_path, aws, chat_app):
    web = make_web(tmp_path, runs_per_user=1, runs_per_day=2)
    assert call(web, chat_app, "POST", "/api/reports/run", {"skill": "tiny-report"})[0] == 202
    code, out = call(web, chat_app, "POST", "/api/reports/run", {"skill": "tiny-report"})
    assert code == 429 and "You have started 1" in out["message"]
    assert call(web, chat_app, "POST", "/api/reports/run", {"skill": "tiny-report"}, who=BEA)[0] == 202
    code, out = call(web, chat_app, "POST", "/api/reports/run", {"skill": "tiny-report"}, who=RAVI)
    assert code == 429 and "The team has started 2" in out["message"]


def test_a_failed_invoke_marks_the_run_failed(tmp_path, aws, chat_app):
    web = make_web(tmp_path, invoke=StubInvoker(fail=True))
    code, out = call(web, chat_app, "POST", "/api/reports/run", {"skill": "tiny-report"})
    assert code == 502 and out["run"]["status"] == "failed"
    assert call(web, chat_app, "GET", "/api/reports")[1]["reports"][0]["status"] == "failed"


def test_the_worker_never_drafts_with_the_fake_model(web, chat_app, sales_db, monkeypatch):
    _, row = call(web, chat_app, "POST", "/api/reports/run", {"skill": "tiny-report"})
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    out = web_api.run_report(row["thread"], web, db=sales_db)          # no provider injected
    assert out["status"] == "failed" and "no real model" in out["error"]
    again = web_api.run_report(row["thread"], web, db=sales_db, provider=FactsFakeProvider())
    assert again["status"] == "failed"                                  # only queued/running runs


def test_the_kill_switch_stops_report_runs(web, chat_app, sales_db):
    _, row = call(web, chat_app, "POST", "/api/reports/run", {"skill": "tiny-report"})
    web.enabled = False
    assert call(web, chat_app, "POST", "/api/reports/run", {"skill": "tiny-report"})[0] == 503
    out = web_api.run_report(row["thread"], web, db=sales_db, provider=FactsFakeProvider())
    assert out["status"] == "failed" and "kill switch" in out["error"]


def test_web_from_env_needs_all_three_settings(monkeypatch):
    for var in ("STATE_TABLE", "CHECKPOINT_TABLE", "BLOB_STORE"):
        monkeypatch.delenv(var, raising=False)
    assert web_api.web_from_env() is None
    monkeypatch.setattr(web_api, "_WEB", None)
    r = web_api.handle(event("GET", "/api/me/threads"), lambda: None)
    assert r["statusCode"] == 503 and "not set up" in r["body"]


def test_web_from_env_shares_the_rate_limit_in_dynamodb(aws, monkeypatch):
    """RATE_LIMIT=dynamodb://<state table> (what Terraform sets): one count for every copy."""
    pytest.importorskip("langgraph_checkpoint_aws")
    from agentic_reporting.core.ratelimit import DynamoRateLimiter, MemoryRateLimiter
    monkeypatch.setenv("STATE_TABLE", "state")
    monkeypatch.setenv("CHECKPOINT_TABLE", "cp")
    monkeypatch.setenv("BLOB_STORE", "s3://arts/reports")
    monkeypatch.delenv("RATE_LIMIT", raising=False)
    assert isinstance(web_api.web_from_env().limiter, MemoryRateLimiter)
    monkeypatch.setenv("RATE_LIMIT", "dynamodb://state")
    one, two = web_api.web_from_env(), web_api.web_from_env()      # two Lambda copies
    assert isinstance(one.limiter, DynamoRateLimiter) and one.limiter.table == "state"
    one.limiter.clock = two.limiter.clock = lambda: 1_800_000_000.0    # all in one window
    assert one.limiter.allow("u:asha", "chat", 2, 60)[0] is True
    assert two.limiter.allow("u:asha", "chat", 2, 60)[0] is True
    assert one.limiter.allow("u:asha", "chat", 2, 60)[0] is False   # the third, across both


def test_the_worker_ignores_threads_it_was_not_given(web, sales_db):
    assert web_api.run_report("never-queued", web, db=sales_db,
                              provider=FactsFakeProvider())["status"] == "unknown"


def test_the_gate_survives_between_two_lambdas_on_dynamodb(tmp_path, aws, chat_app, sales_db):
    """The worker Lambda and the chat Lambda each open their OWN DynamoDB checkpointer."""
    pytest.importorskip("langgraph_checkpoint_aws")
    import boto3

    from agentic_reporting.agents.report.checkpoint import checkpointer_for, table_definition
    boto3.client("dynamodb").create_table(**table_definition("cp"))
    worker = make_web(tmp_path, checkpointer_for("dynamodb://cp"))
    chat = make_web(tmp_path, checkpointer_for("dynamodb://cp"))
    t = run_to_gate(worker, chat_app, sales_db, who=RAVI)
    code, row = call(chat, chat_app, "POST", f"/api/reports/{t}/decision", {"decision": "reject"},
                     who=ASHA)
    assert code == 200 and row["status"] == "rejected" and "report" not in row
    assert audit.find(chat.store, t)["decided_by"] == ASHA_SUB


def test_lambda_invoker_sends_an_async_event(monkeypatch):
    import boto3
    sent: list[dict] = []

    class FakeLambda:
        status = 202

        def invoke(self, **kw):
            sent.append(kw)
            return {"StatusCode": self.status}

    fake = FakeLambda()
    monkeypatch.setattr(boto3, "client", lambda name, **kw: fake)
    invoke = web_api.lambda_invoker("aref-dev-report")
    invoke({"thread": "t1"})
    assert sent == [{"FunctionName": "aref-dev-report", "InvocationType": "Event",
                     "Payload": b'{"thread": "t1"}'}]
    fake.status = 500
    with pytest.raises(RuntimeError, match="500"):
        invoke({"thread": "t2"})


# --- Terraform and Python agree on the two table shapes -----------------------------------------

def _table_block(tf: str, name: str) -> str:
    m = re.search(r'resource "aws_dynamodb_table" "' + name + r'" \{(.*?)\n\}', tf, re.S)
    assert m, f"no table {name} in web.tf"
    return m.group(1)


def test_terraform_tables_match_the_python_table_definitions():
    from agentic_reporting.agents.report.checkpoint import table_definition as cp_table
    from agentic_reporting.core.store.dynamodb import TTL_ATTRIBUTE
    from agentic_reporting.core.store.dynamodb import table_definition as state_table
    tf = (ROOT / "infra" / "modules" / "app" / "web.tf").read_text(encoding="utf-8")
    for name, want in (("state", state_table("x")), ("checkpoints", cp_table("x"))):
        block = _table_block(tf, name)
        keys = {k["KeyType"]: k["AttributeName"] for k in want["KeySchema"]}
        assert f'hash_key     = "{keys["HASH"]}"' in block
        assert f'range_key    = "{keys["RANGE"]}"' in block
        assert 'billing_mode = "PAY_PER_REQUEST"' in block
        for a in want["AttributeDefinitions"]:
            assert re.search(r'name = "' + a["AttributeName"] + r'"\s+type = "S"', block)
    assert f'attribute_name = "{TTL_ATTRIBUTE}"' in _table_block(tf, "state")


def test_a_decision_may_carry_an_edit_and_it_is_recorded(web, chat_app, sales_db):
    """ADR-0027: the decision body may carry edits; ``approval.decide`` checks them."""
    from agentic_reporting.agents.report import reviews
    from agentic_reporting.agents.report.graph import config
    t = run_to_gate(web, chat_app, sales_db)
    region, revenue = web.graph().get_state(config(t)).values["queries"]["by_region"]["rows"][0][:2]
    edit = {"by_region": {"text": f"{region} led with revenue of {revenue}.", "reason": "too_long"}}
    for bad in ({"by_region": {"text": "Revenue was 999,999.9.", "reason": "wording"}}, ["x"]):
        code, out = call(web, chat_app, "POST", f"/api/reports/{t}/decision",
                         {"decision": "approve", "edits": bad})
        assert code == 400 and audit.find(web.store, t) is None
    code, row = call(web, chat_app, "POST", f"/api/reports/{t}/decision",
                     {"decision": "approve", "edits": edit})
    assert code == 200 and row["status"] == "approved"
    [(_, review)] = web.store.query("org", reviews.KIND)
    [section] = review["sections"]
    assert section["edited"] and section["reason"] == "too_long"
    assert section["published_text"] == edit["by_region"]["text"]


# --- Google sign-in (ADR-0028): a first name, never an e-mail, no role --------------------------

from agentic_reporting.core import names  # noqa: E402
from agentic_reporting.core.identity import GOOGLE_NAME, is_google  # noqa: E402

PRIYA_SUB = "51e3bd2a-0004-7000-a000-000000000004"
PRIYA = claims(PRIYA_SUB, "google_109876543210987654321", scope="openid email profile")
PRIYA_MAIL = "priya.k@example.com"
PRIYA_TOKEN = {"authorization": "Bearer tok-priya"}


class StubUserInfo:
    """Stands in for Cognito's /oauth2/userInfo: what Google sent at sign-in, or a failure."""

    def __init__(self, answer: dict | None = None, fail: bool = False) -> None:
        self.answer = answer if answer is not None else {
            "sub": PRIYA_SUB, "given_name": "Priya", "name": "Priya K", "email": PRIYA_MAIL,
            "username": "google_109876543210987654321"}
        self.fail, self.tokens = fail, []

    def __call__(self, token: str) -> dict:
        self.tokens.append(token)
        if self.fail:
            raise OSError("userInfo timed out")
        return self.answer


def as_priya(web, app, method, path, body=None):
    return call(web, app, method, path, body, who=PRIYA, headers=PRIYA_TOKEN)


def test_a_google_user_is_known_by_sub_and_gets_no_role():
    u = user_from_claims(PRIYA)
    assert (u.user_id, u.roles, u.name) == (PRIYA_SUB, frozenset(), GOOGLE_NAME)  # never google_<id>
    assert is_google(PRIYA) and is_google({**PRIYA, "username": "Google_1"})       # either case
    assert not is_google(ASHA) and not is_google(None)
    # an approver is still made only by the group an admin sets
    assert user_from_claims({**PRIYA, "cognito:groups": "[approver]"}).roles == frozenset({"approver"})


def test_a_google_user_sees_their_first_name(web, chat_app):
    web.userinfo = StubUserInfo()
    code, out = as_priya(web, chat_app, "GET", "/api/reports")
    assert code == 200 and out["you"] == {"user_id": PRIYA_SUB, "name": "Priya", "roles": []}
    assert web.userinfo.tokens == ["tok-priya"]          # the token the gateway checked, sent on


def test_the_first_name_is_cached_and_nothing_else_is_kept(web, chat_app):
    web.userinfo = StubUserInfo()
    for _ in range(3):
        assert as_priya(web, chat_app, "GET", "/api/me/threads")[0] == 200
    assert len(web.userinfo.tokens) == 1                  # asked Cognito once, then the cache
    assert web.store.get(f"u:{PRIYA_SUB}", names.KIND, names.KEY) == {"name": "Priya"}


def test_an_email_never_reaches_another_user(web, chat_app):
    web.userinfo = StubUserInfo()
    assert as_priya(web, chat_app, "POST", "/api/reports/run", {"skill": "tiny-report"})[0] == 202
    code, out = call(web, chat_app, "GET", "/api/reports", who=RAVI)
    assert code == 200 and out["reports"][0]["started_by_name"] == "Priya"
    assert PRIYA_MAIL not in json.dumps(out) and "@" not in json.dumps(out["reports"])
    # a "first name" that looks like an e-mail is refused too
    web2 = make_web(web.skills_root.parent, userinfo=StubUserInfo({"given_name": PRIYA_MAIL}))
    sub2 = "51e3bd2a-0005-7000-a000-000000000005"
    who2 = claims(sub2, "google_5", scope="openid email profile")
    assert call(web2, chat_app, "POST", "/api/reports/run", {"skill": "tiny-report"},
                who=who2, headers=PRIYA_TOKEN)[0] == 202
    out = call(web2, chat_app, "GET", "/api/reports", who=RAVI)[1]
    assert "@" not in json.dumps(out["reports"])
    assert {r["started_by_name"] for r in out["reports"]} == {"Priya", GOOGLE_NAME}


def test_a_failed_lookup_says_google_user_and_tries_again(web, chat_app):
    web.userinfo = StubUserInfo(fail=True)
    assert as_priya(web, chat_app, "GET", "/api/reports")[1]["you"]["name"] == GOOGLE_NAME
    assert web.store.get(f"u:{PRIYA_SUB}", names.KIND, names.KEY) is None   # a failure is not kept
    web.userinfo = StubUserInfo()
    assert as_priya(web, chat_app, "GET", "/api/reports")[1]["you"]["name"] == "Priya"


def test_google_off_or_no_token_means_google_user(web, chat_app):
    assert web.userinfo is None                           # AUTH_USERINFO_URL not set
    assert as_priya(web, chat_app, "GET", "/api/reports")[1]["you"]["name"] == GOOGLE_NAME
    web.userinfo = StubUserInfo()
    assert call(web, chat_app, "GET", "/api/reports", who=PRIYA)[1]["you"]["name"] == GOOGLE_NAME
    assert web.userinfo.tokens == []                      # no Authorization header: no lookup


def test_test_users_are_unchanged(web, chat_app):
    web.userinfo = StubUserInfo()
    assert call(web, chat_app, "GET", "/api/reports")[1]["you"] == {
        "user_id": ASHA_SUB, "name": "asha", "roles": ["approver"]}
    assert call(web, chat_app, "GET", "/api/reports", who=RAVI)[1]["you"]["name"] == "ravi"
    assert web.userinfo.tokens == []                      # only Google users are looked up


@pytest.mark.parametrize("value, want", [
    ("Priya", "Priya"), ("  Anne  Marie ", "Anne Marie"), ("x" * 60, "x" * 40),
    ("a@b.c", None), ("", None), ("\x00\x1f", None), (None, None), (7, None),
])
def test_clean_first_name(value, want):
    assert names.clean_first_name(value) == want


def test_bearer_token_and_userinfo_from_env(monkeypatch):
    assert names.bearer_token({"headers": {"Authorization": "Bearer abc"}}) == "abc"
    assert names.bearer_token({"headers": {"authorization": "abc"}}) == "abc"
    assert names.bearer_token({"headers": {}}) is None and names.bearer_token({}) is None
    monkeypatch.delenv("AUTH_USERINFO_URL", raising=False)
    assert names.userinfo_from_env() is None
    monkeypatch.setenv("AUTH_USERINFO_URL", "http://example.com/oauth2/userInfo")
    assert names.userinfo_from_env() is None              # https only
    monkeypatch.setenv("AUTH_USERINFO_URL", "https://x.auth.ap-south-1.amazoncognito.com/oauth2/userInfo")
    assert callable(names.userinfo_from_env())


def test_terraform_sets_the_userinfo_url_only_when_google_is_on():
    tf = (ROOT / "infra" / "modules" / "app" / "web.tf").read_text(encoding="utf-8")
    assert 'local.google_on ? { AUTH_USERINFO_URL = "${local.auth_page_url}/oauth2/userInfo" } : {}' in tf


# --- one dollar cap for every route (day_budget.py) ----------------------------------------------

class CostlyFacts(FactsFakeProvider):
    """The fake report writer, but each call costs a cent."""

    def complete(self, **kw: Any) -> Any:
        r = super().complete(**kw)
        r.cost_usd = 0.01
        return r


def test_a_report_spends_from_the_budget_the_chat_uses(web, chat_app, sales_db):
    web.budget = chat_app.budget
    _, row = call(web, chat_app, "POST", "/api/reports/run", {"skill": "tiny-report"})
    done = web_api.run_report(row["thread"], web, db=sales_db, provider=CostlyFacts())
    usd = done["summary"]["usd"]
    assert done["status"] == "paused" and usd > 0
    assert chat_app.budget.status()["spent_usd"] == pytest.approx(usd)


def test_past_the_cap_no_report_starts_and_no_question_is_answered(web, chat_app):
    web.budget = chat_app.budget
    web.budget.spend(1.0)
    code, out = call(web, chat_app, "POST", "/api/reports/run", {"skill": "tiny-report"})
    assert code == 429 and "everybody together" in out["message"] and web.invoke.calls == []
    code, turn = call(web, chat_app, "POST", "/api/me/ask", {"message": Q_CANADA})
    assert code == 200 and turn["answer"]["status"] == "limited"
    assert chat_app.ask({"question": Q_CANADA})[0] == 429
