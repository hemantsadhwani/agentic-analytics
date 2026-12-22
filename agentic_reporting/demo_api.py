"""The public demo's API: one question in, one checked answer out. Lambda or local.

    POST /api/ask      {"question": "...", "metric": "<name>"?}  ->  the answer as JSON
    GET  /api/health   ->  {"ok", "enabled", "today": {"calls", "spent_usd", ...}}

    python -m agentic_reporting.demo_api --serve                 # http://127.0.0.1:8080, fake model
    python -m agentic_reporting.demo_api --serve --provider bedrock-converse   # real Bedrock

The same ``handle`` runs behind API Gateway (``lambda_handler``) and in the local server, so
what is tested locally is what is deployed.

**Guards, in the order a request meets them** (API Gateway throttling comes first, outside):

1. **Kill switch.** ``DEMO_ENABLED`` must be ``true``; otherwise every question gets 503.
2. **Input.** A question of 1 to 300 characters, no control characters; an optional metric
   name (the reply to a clarifying question) that must be a governed metric.
3. **Daily budget.** One atomic counter per UTC day: a call is admitted only while today's
   calls are under ``DAILY_CALL_CAP`` and today's spend under ``DAILY_USD_CAP``. The
   admission is one conditional write, so parallel requests cannot overshoot the call cap;
   the dollar cap can be passed by at most the requests already in flight. In AWS the
   counter is a DynamoDB item; locally it is in memory.
4. **The chatbot's own checks** (ADR-0006): read-only SQL over linked tables, filters checked,
   numbers checked, documents cited.

The answer returned is the chatbot's answer, trimmed for the page (at most 50 rows). Each
request logs one JSON line (no IP address, the question cut to 300 characters).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from agentic_reporting import jsonlines
from agentic_reporting.providers.model_names import public_reading, shown_name

ROOT = Path(__file__).resolve().parent.parent
REPORT = ROOT / "docs" / "examples" / "aw_monthly_2013-11.html"   # published as /report.html
MAX_QUESTION = 300
MAX_ROWS = 50
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_METRIC = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


# --- budget -------------------------------------------------------------------------------

def today() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


class MemoryBudget:
    """Local stand-in for the DynamoDB counter."""

    def __init__(self, call_cap: int, usd_cap: float) -> None:
        self.call_cap, self.usd_cap = call_cap, usd_cap
        self.days: dict[str, dict[str, float]] = {}
        self.lock = threading.Lock()

    def admit(self) -> bool:
        with self.lock:
            d = self.days.setdefault(today(), {"calls": 0, "spent_usd": 0.0})
            if d["calls"] >= self.call_cap or d["spent_usd"] >= self.usd_cap:
                return False
            d["calls"] += 1
            return True

    def add_calls(self, n: int) -> None:
        """Model calls past the one ``admit`` counted (an investigation makes several)."""
        with self.lock:
            self.days.setdefault(today(), {"calls": 0, "spent_usd": 0.0})["calls"] += n

    def spend(self, usd: float) -> None:
        with self.lock:
            self.days.setdefault(today(), {"calls": 0, "spent_usd": 0.0})["spent_usd"] += usd

    def status(self) -> dict[str, Any]:
        d = self.days.get(today(), {"calls": 0, "spent_usd": 0.0})
        return {"day": today(), "calls": int(d["calls"]), "spent_usd": round(d["spent_usd"], 6),
                "call_cap": self.call_cap, "usd_cap": self.usd_cap}


class DynamoBudget:
    """One item per UTC day: ``{day, calls, spent_usd, expires}``; expired by TTL after 30 days."""

    def __init__(self, table: str, call_cap: int, usd_cap: float, client: Any = None,
                 key_prefix: str = "") -> None:
        self.table, self.call_cap, self.usd_cap = table, call_cap, usd_cap
        self._client = client
        self.key_prefix = key_prefix      # "investigate#": a second counter in the same table

    def _key(self) -> dict[str, Any]:
        return {"day": {"S": self.key_prefix + today()}}

    @property
    def client(self) -> Any:
        if self._client is None:
            import boto3
            self._client = boto3.client("dynamodb")
        return self._client

    def admit(self) -> bool:
        expires = int((datetime.now(UTC) + timedelta(days=30)).timestamp())
        try:
            self.client.update_item(
                TableName=self.table, Key=self._key(),
                UpdateExpression="ADD calls :one SET expires = :exp",
                ConditionExpression="attribute_not_exists(calls) OR "
                                    "(calls < :cap AND (attribute_not_exists(spent_usd) "
                                    "OR spent_usd < :usd))",
                ExpressionAttributeValues={":one": {"N": "1"}, ":cap": {"N": str(self.call_cap)},
                                           ":usd": {"N": str(self.usd_cap)},
                                           ":exp": {"N": str(expires)}})
            return True
        except self.client.exceptions.ConditionalCheckFailedException:
            return False

    def spend(self, usd: float) -> None:
        if usd > 0:
            self.client.update_item(
                TableName=self.table, Key=self._key(),
                UpdateExpression="ADD spent_usd :c",
                ExpressionAttributeValues={":c": {"N": f"{usd:.8f}"}})

    def add_calls(self, n: int) -> None:
        """Model calls past the one ``admit`` counted (an investigation makes several)."""
        if n > 0:
            self.client.update_item(
                TableName=self.table, Key=self._key(), UpdateExpression="ADD calls :n",
                ExpressionAttributeValues={":n": {"N": str(int(n))}})

    def status(self) -> dict[str, Any]:
        item = self.client.get_item(TableName=self.table, Key=self._key(),
                                    ConsistentRead=True).get("Item", {})
        return {"day": today(), "calls": int(item.get("calls", {}).get("N", 0)),
                "spent_usd": round(float(item.get("spent_usd", {}).get("N", 0)), 6),
                "call_cap": self.call_cap, "usd_cap": self.usd_cap}


# --- the app ------------------------------------------------------------------------------

@dataclass(frozen=True)
class DemoSetup:
    """What a ``Demo`` is built from: the warehouse, the model provider's name, the embedder,
    the daily budget, the kill switch, and the folder for the document index (None: the
    ``DEMO_WORKDIR`` setting, else the repo's ``.agentic_reporting``)."""
    db: Path
    provider_name: str
    embedder: str
    budget: Any
    enabled: bool = True
    workdir: Path | None = None


class Demo:
    """Everything a request needs, built once per process (one Lambda cold start)."""

    def __init__(self, setup: DemoSetup) -> None:
        from agentic_reporting.chat import documents_for, get_providers, knowledge
        self.enabled, self.budget = setup.enabled, setup.budget
        work = setup.workdir or Path(os.environ.get("DEMO_WORKDIR", ROOT / ".agentic_reporting"))
        self.db = setup.db
        self.sql_p, self.ans_p = get_providers(setup.provider_name, self.db)
        if setup.provider_name == "fake":
            from agentic_reporting.rag import FakeRagProvider
            doc_p: Any = FakeRagProvider()
        else:
            doc_p = self.sql_p
        self._docs = documents_for(self.db, "retrieve", doc_p, setup.embedder, work)
        # Uploaded documents (ADR-0038): None here; ``cloud_api`` sets a ``RemoteDocs`` that
        # keeps the index in step with the one the ingestion pipeline writes to S3.
        self.remote_docs: Any = None
        self.graph, _ = knowledge(self.db)
        self.metrics = {d["name"] for _, d in self.graph.nodes(data=True) if d.get("kind") == "metric"}
        self.label = f"{getattr(self.sql_p, 'name', '?')}/{getattr(self.sql_p, 'model', '?')}"
        # The question reader (ADR-0032): its own provider, never ``sql_p`` (that one writes
        # SQL, answers and forecast picks). Off unless READER_MODEL_ID is set.
        from agentic_reporting.reader import reader_from_env
        self.reader = reader_from_env()

    @property
    def docs(self) -> Any:
        """The documents route for this request: the image's own sources, plus the uploaded
        documents' rows when an index of them exists (``remote_index``)."""
        return self.remote_docs.current() if self.remote_docs is not None else self._docs

    @docs.setter
    def docs(self, value: Any) -> None:
        self._docs = value
        if getattr(self, "remote_docs", None) is not None:
            self.remote_docs.baked = value
            self.remote_docs.adopted = None       # a new baked index holds none of the rows yet

    def current_forecasts(self) -> Any:
        """The forecast route's settings for this request. None here: the public demo has no
        forecast store, so forecast questions answer "not set up". ``cloud_api`` overrides it."""
        return None

    def knowledge_graph(self) -> Any:
        """The graph route's settings (``graph_chat.Graph``), or None: graph questions then go
        to the documents. ``cloud_api`` builds one when ``NEPTUNE_GRAPH_ID`` is set."""
        return None

    # --- investigations (ADR-0035) --------------------------------------------------------------
    def investigator(self, body: dict[str, Any]) -> Any:
        """An investigator for this request, or None (today's chat, exactly). Only when
        ``INVESTIGATE_ENABLED=1`` AND the request carries ``"investigate": True``: the AG-UI
        route sets that flag; ``route`` strips it from a raw body, and the service's buffered
        request model never carries it."""
        from agentic_reporting.investigate.investigator import enabled, investigator_for
        if body.get("investigate") is not True or not enabled():
            return None
        return investigator_for(self, owner="org", store=self.investigation_store(),
                                admit=self._admit_investigation,
                                charge_calls=getattr(self.budget, "add_calls", None))

    def investigation_counter(self) -> Any:
        """Today's public investigations: ``INVESTIGATE_DAILY_MAX`` a day, a second counter
        (key ``investigate#<day>``) in the budget table, or in memory locally."""
        if getattr(self, "_inv_counter", None) is None:
            from agentic_reporting.investigate.limits import caps
            cap = caps().daily_investigations
            table = os.environ.get("BUDGET_TABLE")
            self._inv_counter = (DynamoBudget(table, cap, 1e9, key_prefix="investigate#")
                                 if table else MemoryBudget(cap, 1e9))
        return self._inv_counter

    def _admit_investigation(self) -> str | None:
        c = self.investigation_counter()
        if c.admit():
            return None
        return (f"Today's investigations are used up ({c.call_cap} a day). It resets at "
                "midnight UTC. You can still ask for the numbers of one period.")

    def investigation_store(self) -> Any:
        """Where run records go: the state table in the cloud (``STATE_TABLE``), else
        ``STATE_STORE`` if set, else nowhere (the record is logged only)."""
        if getattr(self, "_inv_store", None) is None:
            from agentic_reporting.store import open_store
            if os.environ.get("STATE_TABLE"):
                self._inv_store = open_store(f"dynamodb://{os.environ['STATE_TABLE']}")
            elif os.environ.get("STATE_STORE"):
                self._inv_store = open_store()
        return getattr(self, "_inv_store", None)

    def ops(self) -> tuple[int, dict[str, Any]]:
        """The public Operations view: the last 24 hours of answers (ops.py)."""
        from agentic_reporting import ops
        return 200, ops.summary(self.investigation_store())

    def ops_trace(self, key: str) -> tuple[int, dict[str, Any]]:
        """One answer's trace for the Operations view, or 404."""
        from agentic_reporting import ops
        found = ops.trace(self.investigation_store(), key)
        return (200, found) if found is not None else (404, {"error": "not_found"})

    def health(self) -> tuple[int, dict[str, Any]]:
        try:
            b = self.budget.status()
        except Exception as e:  # noqa: BLE001  health must answer even if the counter is down
            b = {"error": type(e).__name__}
        from agentic_reporting.investigate.investigator import health as investigate_health
        try:
            inv: dict[str, Any] | None = investigate_health(self)
        except Exception as e:  # noqa: BLE001  health must answer; the smoke test reads None as "does not say"
            inv = {"error": type(e).__name__}
        from agentic_reporting import metrics, tracing
        return 200, {"ok": True, "enabled": self.enabled, "model": self.label, "today": b,
                     "reader": shown_name(getattr(self.reader, "model", None)), "investigate": inv,
                     # ADR-0037: where spans go (log | otlp | None = off) and the metrics namespace
                     "observability": {"traces": tracing.export_mode(),
                                       "metrics": metrics.namespace()}}

    def ask(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if not self.enabled:
            return 503, {"error": "paused", "message": "The demo is paused by its owner."}
        q = body.get("question")
        if not isinstance(q, str) or not q.strip():
            return 400, {"error": "bad_request", "message": "Type a question."}
        q = " ".join(q.split())
        if len(q) > MAX_QUESTION or _CONTROL.search(q):
            return 400, {"error": "bad_request",
                         "message": f"Keep the question under {MAX_QUESTION} characters."}
        metric = body.get("metric")
        if metric is not None and (not isinstance(metric, str) or not _METRIC.match(metric)
                                   or (self.metrics and metric not in self.metrics)):
            return 400, {"error": "bad_request", "message": "Unknown metric."}
        if not self.budget.admit():
            return 429, {"error": "budget", "message": "Today's demo budget is used up. "
                         "It resets at midnight UTC.", "today": self.budget.status()}
        from agentic_reporting import metrics, ops
        from agentic_reporting.chat import AskOptions, ask
        t0 = time.perf_counter()
        with metrics.answering() as m:      # one metrics line per answer; a raise is an error
            options = AskOptions(metric=metric, documents=self.docs,
                                 forecasts=self.current_forecasts(), graph=self.knowledge_graph(),
                                 reader=self.reader, investigator=self.investigator(body))
            a = ask(q, self.db, self.sql_p, self.ans_p, options=options)
            m.update(route=a.route, status=a.status, cost_usd=a.cost_usd)
        try:
            self.budget.spend(a.cost_usd)
        except Exception as e:  # noqa: BLE001  the answer is already paid for; log, don't fail
            log({"event": "budget_spend_failed", "error": type(e).__name__})
        out = public(a)
        if m.get("trace"):
            out["trace"] = m["trace"]           # the answer's own trace, drawn under it
        ops.record(self.investigation_store(), m, seconds=m["seconds"])
        log({"event": "ask", "status": a.status, "route": a.route, "chars": len(q),
             "question": q[:MAX_QUESTION], "cost_usd": round(a.cost_usd, 7),
             "latency_ms": int((time.perf_counter() - t0) * 1000), "model": a.model,
             "reader": (a.reader or {}).get("outcome")})
        return 200, out


def public(a: Any) -> dict[str, Any]:
    """The answer, trimmed for the page."""
    d = a.to_dict()
    d["rows"], d["reader"] = d["rows"][:MAX_ROWS], public_reading(d["reader"])
    d["rows_truncated"] = len(a.rows) > MAX_ROWS or a.truncated
    chk = a.check or {}
    d["check"] = {"ok": chk.get("ok"), "numbers_checked": chk.get("numbers_checked"),
                  "unsupported": chk.get("unsupported", [])} if chk else None
    for k in ("first_sql", "truncated"):
        d.pop(k, None)
    if d.get("cypher") is None:
        d.pop("cypher", None)
    return d


def log(rec: dict[str, Any]) -> None:
    jsonlines.emit({"at": datetime.now(UTC).isoformat(timespec="seconds"), **rec})


# --- Lambda -------------------------------------------------------------------------------

_DEMO: Demo | None = None


def _cold_start() -> Demo:
    return Demo(lambda_setup())


def lambda_setup() -> DemoSetup:
    """Copy the read-only package files to /tmp (SQLite and the index write small files).
    Returns what ``Demo`` is built from, from the environment."""
    tmp = Path(os.environ.get("DEMO_WORKDIR", "/tmp/demo"))
    tmp.mkdir(parents=True, exist_ok=True)
    src_db = ROOT / "samples" / "adventureworks.sqlite"
    db = tmp / src_db.name
    if not db.exists():
        shutil.copy2(src_db, db)
    embedder = os.environ.get("EMBEDDER", "titan")
    idx_name = f"docs_{db.stem}_{embedder}.sqlite"
    src_idx = ROOT / ".agentic_reporting" / idx_name
    if src_idx.exists() and not (tmp / idx_name).exists():
        shutil.copy2(src_idx, tmp / idx_name)
    table = os.environ.get("BUDGET_TABLE")
    calls, usd = int(os.environ.get("DAILY_CALL_CAP", "300")), float(os.environ.get("DAILY_USD_CAP", "1.0"))
    budget = DynamoBudget(table, calls, usd) if table else MemoryBudget(calls, usd)
    return DemoSetup(db, os.environ.get("LLM_PROVIDER", "bedrock-converse"), embedder, budget,
                     enabled=os.environ.get("DEMO_ENABLED", "false").lower() == "true", workdir=tmp)


def _app() -> Demo:
    global _DEMO
    if _DEMO is None:
        _DEMO = _cold_start()
    return _DEMO


def lambda_handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """API Gateway HTTP API (payload 2.0)."""
    return route(event, _app)


def origin_refused(event: dict[str, Any]) -> dict[str, Any] | None:
    """A 403 response if the CloudFront secret header is wrong, else None. Only CloudFront
    knows the secret: calling API Gateway directly would skip the page's limits."""
    secret = os.environ.get("ORIGIN_SECRET")
    if secret:
        import hmac
        got = (event.get("headers") or {}).get("x-origin-verify", "")
        if not hmac.compare_digest(got.encode(), secret.encode()):
            return {"statusCode": 403, "headers": {"content-type": "application/json"},
                    "body": json.dumps({"error": "forbidden"})}
    return None


def route(event: dict[str, Any], get_app: Any) -> dict[str, Any]:
    """The secret check, then one route. ``get_app()`` builds the app on first use, so a
    request without the secret never pays for a cold start. Shared with ``cloud_api``."""
    if (refused := origin_refused(event)) is not None:
        return refused
    app = get_app()
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    path = event.get("rawPath", "")
    if method == "GET" and path.endswith("/health"):
        code, body = app.health()
    elif method == "POST" and path.endswith("/ask"):
        raw = event.get("body") or ""
        if event.get("isBase64Encoded"):
            import base64
            raw = base64.b64decode(raw).decode("utf-8", "replace")
        if len(raw) > 4096:
            code, body = 413, {"error": "too_large", "message": "Request too large."}
        else:
            try:
                parsed = json.loads(raw)
                parsed = parsed if isinstance(parsed, dict) else {}
                parsed.pop("investigate", None)     # internal: only the AG-UI route sets it
                code, body = app.ask(parsed)
                from agentic_reporting import tracing
                tracing.flush()   # Lambda freezes after the response; send spans first
            except json.JSONDecodeError:
                code, body = 400, {"error": "bad_request", "message": "Send JSON."}
    else:
        code, body = 404, {"error": "not_found"}
    return {"statusCode": code, "headers": {"content-type": "application/json",
                                            "cache-control": "no-store"},
            "body": json.dumps(body, default=str)}


# --- local server -------------------------------------------------------------------------

def serve(demo: Demo, site: Path, port: int) -> None:
    class H(SimpleHTTPRequestHandler):
        def __init__(self, *a: Any, **kw: Any) -> None:
            super().__init__(*a, directory=str(site), **kw)

        def _json(self, code: int, body: dict[str, Any]) -> None:
            data = json.dumps(body, default=str).encode("utf-8")
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            if self.path.startswith("/api/health"):
                self._json(*demo.health())
            elif self.path.split("?")[0] == "/report.html":     # one copy: docs/examples
                data = REPORT.read_bytes()
                self.send_response(200)
                self.send_header("content-type", "text/html; charset=utf-8")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            else:
                super().do_GET()

        def do_POST(self) -> None:  # noqa: N802
            if not self.path.startswith("/api/ask"):
                self._json(404, {"error": "not_found"})
                return
            n = int(self.headers.get("content-length") or 0)
            if n > 4096:
                self._json(413, {"error": "too_large"})
                return
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except json.JSONDecodeError:
                self._json(400, {"error": "bad_request", "message": "Send JSON."})
                return
            self._json(*demo.ask(body if isinstance(body, dict) else {}))

    httpd = ThreadingHTTPServer(("127.0.0.1", port), H)
    print(f"demo at http://127.0.0.1:{port}  (model {demo.label}; Ctrl+C to stop)")
    httpd.serve_forever()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--serve", action="store_true")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--provider", default="fake")
    ap.add_argument("--embedder", default=None, help="default: fake with --provider fake, else titan")
    ap.add_argument("--db", default=str(ROOT / "samples" / "adventureworks.sqlite"))
    ap.add_argument("--site", default=str(ROOT / "demo" / "site"))
    args = ap.parse_args(argv)
    if not args.serve:
        ap.print_help()
        return 0
    embedder = args.embedder or ("fake" if args.provider == "fake" else "titan")
    demo = Demo(DemoSetup(Path(args.db), args.provider, embedder, MemoryBudget(300, 1.0)))
    serve(demo, Path(args.site), args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
