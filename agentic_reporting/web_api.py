"""The signed-in web API: your own chat, your memory, and the report gate (ADR-0025).

    POST /api/me/ask                      {"message", "thread"?}   -> your turn, with "Read as"
    GET  /api/me/threads                  -> your threads, newest first
    GET  /api/me/threads/{id}             -> one of YOUR threads, turn by turn
    GET  /api/me/memory                   -> what is remembered for you
    POST /api/reports/run                 {"skill"}                -> 202: a run is queued
    GET  /api/reports                     -> recent report runs (shared by the team)
    GET  /api/reports/{thread}            -> one run: status, checks, its page
    POST /api/reports/{thread}/decision   {"decision", "note"?, "edits"?} -> approve or reject

``edits`` (optional, ADR-0027) is ``{section id: {"text", "reason"}}``, checked by
``approval.decide``. The page has no editor yet; the 4 KB body cap fits one or two sections.

**Who you are comes only from the token.** API Gateway's JWT authorizer checks the token
(signature, issuer, audience, expiry) before this code runs, and puts its claims in
``requestContext.authorizer.jwt.claims``. ``identity.user_from_claims`` turns them into a
``User``. Nothing in the body or in a header the browser sets can change who you are: a
``"user"`` field in the body is never read.

**Below this file nothing is new.** A chat turn is ``session.ask_as`` (ADR-0021, 0022), a
decision is ``approval.decide`` (ADR-0024). This file only checks input, picks the user from
the token and turns exceptions into HTTP codes.

**Why report runs go to a second Lambda.** A report run makes about 7 model calls and takes
20 to 60 s. API Gateway gives up on a request after 30 s. So ``POST /api/reports/run`` only
writes a "queued" row and invokes the report Lambda *asynchronously* (``InvocationType=
Event``: AWS queues the call and answers at once). The report Lambda (``report_worker``)
runs the graph to the gate, saves the pause in the DynamoDB checkpointer and writes the
preview page. The page polls ``GET /api/reports/{thread}``. A decision makes no model call
(render and publish only), so it runs here, inside the 30 s.

Records:

* report run rows: owner ``org``, kind ``report_run``, key = thread. The DynamoDB
  checkpointer cannot list threads (ADR-0024), so this row is how the page finds runs.
* daily counters: kind ``report_runs``, one per user and one for ``org`` (the caps).
"""

from __future__ import annotations

import json
import math
import os
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentic_reporting import report_rows
from agentic_reporting.demo_api import MAX_QUESTION, log, origin_refused, public
from agentic_reporting.identity import ORG, NotSignedIn, User, is_google, owner_of, user_from_claims
from agentic_reporting.names import bearer_token, userinfo_from_env, with_first_name
from agentic_reporting.store.base import AddOptions

ROOT = Path(__file__).resolve().parent.parent
RUN_KIND = report_rows.KIND       # one row per report run started on the web (owner org)
MAX_BODY = 4096
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_ID = re.compile(r"[A-Za-z0-9._-]{1,128}")       # a thread id: one safe file-name segment
_THREAD = re.compile(r"^/api/me/threads/([^/]+)$")
_REPORT = re.compile(r"^/api/reports/([^/]+)$")
_DECISION = re.compile(r"^/api/reports/([^/]+)/decision$")
OPEN = ("queued", "running")      # a run the report Lambda may still work on


def is_web_path(path: str) -> bool:
    """True for the signed-in routes. Checked BEFORE the public routes, because
    ``/api/me/ask`` also ends in ``/ask``."""
    return path.startswith("/api/me/") or path == "/api/reports" or path.startswith("/api/reports/")


def respond(code: int, body: dict[str, Any] | list[Any]) -> dict[str, Any]:
    return {"statusCode": code, "headers": {"content-type": "application/json",
                                            "cache-control": "no-store"},
            "body": json.dumps(body, default=str)}


def claims_of(event: dict[str, Any]) -> dict[str, Any] | None:
    """The verified claims API Gateway passed in, or None.

    Defence in depth: if ``AUTH_ISSUER`` / ``AUTH_CLIENT_ID`` are set, the claims must name
    that issuer and app client. Then a route wired to the wrong authorizer still fails closed.
    """
    claims = (((event.get("requestContext") or {}).get("authorizer") or {}).get("jwt") or {}).get("claims")
    if not isinstance(claims, dict):
        return None
    issuer, client = os.environ.get("AUTH_ISSUER"), os.environ.get("AUTH_CLIENT_ID")
    if issuer and claims.get("iss") != issuer:
        return None
    if client and claims.get("client_id") != client:
        return None
    return claims


def _now_iso(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).isoformat(timespec="seconds")


def lambda_invoker(function: str) -> Callable[[dict[str, Any]], None]:
    """Start ``function`` asynchronously with ``payload``; AWS answers 202 at once."""
    import boto3
    client = boto3.client("lambda")

    def invoke(payload: dict[str, Any]) -> None:
        r = client.invoke(FunctionName=function, InvocationType="Event",
                          Payload=json.dumps(payload).encode("utf-8"))
        if r.get("StatusCode") != 202:
            raise RuntimeError(f"report Lambda answered {r.get('StatusCode')}")
    return invoke


@dataclass(frozen=True)
class WebStores:
    """Where the signed-in routes keep things. ``store`` is the state store; ``checkpointer``
    holds paused report runs (DynamoDB in the cloud); ``blobs`` holds the preview pages and
    published reports. ``blob_url`` and ``store_url`` are the URLs of ``blobs`` and ``store``,
    which a report run carries in its state.
    ``limiter`` is the per-minute question limit. On AWS it is ``RATE_LIMIT=dynamodb://<state
    table>``, so every Lambda copy shares one count (ADR-0020). None: in memory, each copy
    counts on its own (enough for tests and dev on one machine)."""
    store: Any
    checkpointer: Any
    blobs: Any
    blob_url: str | None = None
    store_url: str | None = None
    limiter: Any = None


@dataclass(frozen=True)
class WebSettings:
    """The report settings: where the skills are, the daily caps (per person and for the
    team), and the kill switch (DEMO_ENABLED), which stops report runs too."""
    skills_root: Path = ROOT / "skills"
    runs_per_user: int = 3
    runs_per_day: int = 20
    enabled: bool = True


class Web:
    """What the signed-in routes need, built once per cold start (``web_from_env``).

    ``stores`` and ``settings`` are described on their classes. ``invoke`` starts the report
    Lambda.
    """

    def __init__(self, stores: WebStores, invoke: Callable[[dict], None],
                 settings: WebSettings = WebSettings(), *,
                 clock: Callable[[], float] = time.time, userinfo: Any = None) -> None:
        from agentic_reporting.ratelimit import MemoryRateLimiter
        self.store, self.checkpointer, self.blobs = stores.store, stores.checkpointer, stores.blobs
        self.invoke = invoke
        self.userinfo = userinfo         # Cognito's userInfo, for a Google user's first name (names.py)
        self.blob_url, self.store_url = stores.blob_url, stores.store_url
        self.limiter = stores.limiter or MemoryRateLimiter()
        self.skills_root = Path(settings.skills_root)
        self.runs_per_user, self.runs_per_day = settings.runs_per_user, settings.runs_per_day
        self.enabled = settings.enabled  # the kill switch (DEMO_ENABLED) stops report runs too
        self.clock = clock
        self._graph: Any = None
        self._deps: Any = None

    # --- shared helpers ---------------------------------------------------------------------
    def graph(self) -> Any:
        """The report graph for decisions: no provider (a decision makes no model call)."""
        if self._graph is None:
            from agentic_reporting.graph import build_graph
            self._graph = build_graph(self.checkpointer, store=self.store, blobs=self.blobs)
        return self._graph

    def skills(self) -> list[str]:
        from agentic_reporting.skills import skill_folders
        return [p.name for p in skill_folders(self.skills_root)]

    def deps(self, app: Any) -> Any:
        """``session.Deps`` from the chat app: the same database, models and documents as the
        public page, plus this user's state store and limiter. ``embedder=None``: the "you
        asked before" hint is off in the cloud (it would add a model call per question)."""
        from agentic_reporting.session import Deps
        if self._deps is None:
            self._deps = Deps(app.db, app.sql_p, app.ans_p, self.store, self.limiter, clock=self.clock)
        self._deps.documents = app.docs                   # new uploads may have arrived
        self._deps.forecasts = app.current_forecasts()    # the store may have changed
        self._deps.graph = getattr(app, "knowledge_graph", lambda: None)()
        self._deps.reader = getattr(app, "reader", None)
        return self._deps

    # --- chat ---------------------------------------------------------------------------------
    def ask(self, user: User, body: dict[str, Any], app: Any) -> tuple[int, dict[str, Any]]:
        if not app.enabled:
            return 503, {"error": "paused", "message": "The demo is paused by its owner."}
        msg = body.get("message")
        if not isinstance(msg, str) or not msg.strip():
            return 400, {"error": "bad_request", "message": "Type a question."}
        msg = " ".join(msg.split())
        if len(msg) > MAX_QUESTION or _CONTROL.search(msg):
            return 400, {"error": "bad_request",
                         "message": f"Keep the question under {MAX_QUESTION} characters."}
        thread = body.get("thread")
        if thread is not None and (not isinstance(thread, str) or not 1 <= len(thread) <= 64):
            return 400, {"error": "bad_request", "message": "Bad thread id."}
        from agentic_reporting import metrics
        from agentic_reporting.session import ask_as
        t0 = time.perf_counter()
        deps = self.deps(app)
        deps.investigator = self.investigator(user, body, app)
        with metrics.answering(signed_in=True) as m:
            t = ask_as(user, msg, deps, thread=thread)
            m.update(route=t.answer.route, status=t.status, cost_usd=t.answer.cost_usd)
        log({"event": "me_ask", "user": user.user_id, "thread": t.thread, "turn": t.turn,
             "status": t.status, "route": t.answer.route, "cost_usd": round(t.answer.cost_usd, 7),
             "latency_ms": int((time.perf_counter() - t0) * 1000)})
        answer = public(t.answer)
        if m.get("trace"):
            answer["trace"] = m["trace"]        # the answer's own trace, drawn under it
        from agentic_reporting import ops
        ops.record(self.store, m, seconds=m["seconds"])   # owner "org": numbers only, no user id
        return 200, {"thread": t.thread, "turn": t.turn, "message": msg,
                     "standalone": t.standalone,
                     "read_as": t.standalone if t.standalone != msg else None,
                     "rewrites": t.rewrites, "answer": answer}

    def investigator(self, user: User, body: dict[str, Any], app: Any) -> Any:
        """An investigator for this turn, or None (today's chat). Only with
        ``INVESTIGATE_ENABLED=1`` and the internal ``"investigate": True`` that the AG-UI route
        sets (``handle`` strips it from a raw body). Counted per user: the investigation's
        model calls and cost go on the user's daily budget, and ``INVESTIGATE_DAILY_MAX``
        investigations a day."""
        from agentic_reporting.investigate.investigator import enabled, investigator_for
        if body.get("investigate") is not True or not enabled():
            return None
        from agentic_reporting.investigate.limits import caps
        owner, cap = owner_of(user), caps().daily_investigations

        def day_key() -> tuple[str, int]:
            now = self.clock()
            return _now_iso(now)[:10], int((math.floor(now / 86400) + 3) * 86400)

        def admit() -> str | None:
            day, expires = day_key()
            ok = self.store.add(owner, "budget", day, {"investigations": 1},
                                AddOptions(limits={"investigations": cap}, expires_at=expires))
            return None if ok is not None else (
                f"You have run {cap} investigations today, the most allowed. It resets at "
                "00:00 UTC. You can still ask for the numbers of one period.")

        def charge_calls(n: int) -> None:
            day, expires = day_key()
            for who in (owner, ORG):            # the person's day, and everybody's (chat_limits)
                self.store.add(who, "budget", day, {"calls": n}, AddOptions(expires_at=expires))
        return investigator_for(app, owner=owner, store=self.store, admit=admit,
                                charge_calls=charge_calls)

    def threads(self, user: User) -> tuple[int, dict[str, Any]]:
        from agentic_reporting.session import threads
        return 200, {"threads": [{"id": k, "title": b.get("title"), "turns": b.get("turns"),
                                  "updated_at": b.get("updated_at")}
                                 for k, b in threads(self.store, owner_of(user))]}

    def thread(self, user: User, thread: str) -> tuple[int, dict[str, Any]]:
        """One of the caller's threads. Someone else's id and a made-up id get the SAME 404,
        so nobody can find out which thread ids exist."""
        from agentic_reporting.session import get_thread, turn_key
        owner = owner_of(user)
        body = get_thread(self.store, owner, thread)
        if body is None:
            return 404, {"error": "not_found", "message": "No such thread among your threads."}
        turns = []
        for n in range(1, int(body.get("turns", 0)) + 1):
            tb = self.store.get(owner, "turn", turn_key(thread, n)) or {}
            turns.append({k: tb.get(k) for k in ("at", "message", "standalone", "status", "route",
                                                 "text", "rewrites", "options")})
        return 200, {"id": thread, "title": body.get("title"), "turns": turns}

    def memory(self, user: User) -> tuple[int, dict[str, Any]]:
        from agentic_reporting import memory, preferences
        from agentic_reporting.session import remembered
        owner = owner_of(user)
        return 200, {"text": remembered(self.store, owner),
                     "terms": [{"id": f"term:{k}", "phrase": b.get("phrase"),
                                "target": b.get("target"), "label": b.get("label")}
                               for k, b in memory.terms(self.store, owner)],
                     "default_scope": preferences.scope(self.store, owner)}

    # --- reports ------------------------------------------------------------------------------
    def run(self, user: User, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Queue a report run. Any signed-in user may start one (ADR-0025): starting costs a
        few model calls and publishes nothing; only an approver can publish."""
        if not self.enabled:
            return 503, {"error": "paused", "message": "The demo is paused by its owner."}
        skill = body.get("skill")
        allowed = self.skills()
        if skill not in allowed:
            return 400, {"error": "bad_request", "message": f"Pick a report: {', '.join(allowed)}."}
        now = self.clock()
        if not report_rows.count_run(self.store, owner_of(user), self.runs_per_user, now):
            return 429, {"error": "limit", "message": f"You have started {self.runs_per_user} "
                         "report runs today, the most allowed. It resets at 00:00 UTC."}
        if not report_rows.count_run(self.store, ORG, self.runs_per_day, now):
            return 429, {"error": "limit", "message": f"The team has started {self.runs_per_day} "
                         "report runs today, the most allowed. It resets at 00:00 UTC."}
        stamp = datetime.fromtimestamp(now, UTC).strftime("%Y%m%dT%H%M%SZ")
        thread = f"{skill}-{stamp}-{uuid.uuid4().hex[:6]}"
        row = {"thread": thread, "skill": skill, "started_by": user.user_id,
               "started_by_name": user.name, "started_at": _now_iso(now), "status": "queued"}
        report_rows.create(self.store, row)
        try:
            self.invoke({"thread": thread})        # the worker reads everything else from the row
        except Exception as e:  # noqa: BLE001  say it failed; never leave a run "queued" forever
            row.update(status="failed", error=f"could not start: {type(e).__name__}")
            report_rows.save(self.store, row, now)
            return 502, {"error": "not_started", "message": "The report could not be started.",
                         "run": row}
        log({"event": "report_queued", "thread": thread, "skill": skill, "user": user.user_id})
        return 202, row

    def reports(self, user: User) -> tuple[int, dict[str, Any]]:
        now = self.clock()
        rows = [report_rows.shown(self.store, b, now) for b in report_rows.newest(self.store)]
        for r in rows:
            r["mine"] = r.get("started_by") == user.user_id
        return 200, {"reports": rows, "skills": self.skills(),
                     "you": {"user_id": user.user_id, "name": user.name, "roles": sorted(user.roles)}}

    def report(self, user: User, thread: str) -> tuple[int, dict[str, Any]]:
        """One run, with its page: the published report if there is one, else the preview."""
        row = self.store.get(ORG, RUN_KIND, thread) if _ID.fullmatch(thread) else None
        if row is None:
            return 404, {"error": "not_found", "message": "No such report run."}
        row = report_rows.shown(self.store, row, self.clock())
        key = row.get("report") or row.get("preview")
        page = self.blobs.get(key) if key else None
        return 200, {**row, "mine": row.get("started_by") == user.user_id,
                     "html": page.decode("utf-8") if page else None}

    def decision(self, user: User, thread: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """One decision at the gate: the input, the run, and only one request at a time."""
        from agentic_reporting.approval import GateAnswer
        what, note, edits = body.get("decision"), body.get("note", ""), body.get("edits")
        if what not in ("approve", "reject") or not isinstance(note, str):
            return 400, {"error": "bad_request", "message": "Send decision approve or reject."}
        if edits is not None and not isinstance(edits, dict):
            return 400, {"error": "bad_request", "message": "edits must be {section: {text, reason}}."}
        row = self.store.get(ORG, RUN_KIND, thread) if _ID.fullmatch(thread) else None
        if row is None:
            return 404, {"error": "not_found", "message": "No such report run."}
        if not report_rows.claim(self.store, thread, user.user_id, self.clock()):
            return 409, {"error": "busy", "message": "Someone is deciding this report right now. "
                         "Look again in a moment."}
        try:
            return self._decide(user, row, GateAnswer(what, note, edits=edits))
        finally:
            report_rows.release(self.store, thread)

    def _decide(self, user: User, row: dict[str, Any], answer: Any) -> tuple[int, dict[str, Any]]:
        """``approval.decide`` with the user from the token. Every check is in there."""
        from agentic_reporting.approval import NotAllowed, NotPaused, decide
        from agentic_reporting.graph import report_key
        thread = row["thread"]
        try:
            state = decide(self.graph(), thread, user, answer)
        except NotAllowed as e:
            log({"event": "report_refused", "thread": thread, "user": user.user_id})
            return 403, {"error": "forbidden", "message": f"{e}. Nothing was published or recorded."}
        except NotPaused as e:
            return 409, {"error": "not_paused", "message": str(e)}
        except ValueError as e:          # a bad edit (ADR-0027); nothing was resumed
            return 400, {"error": "bad_request", "message": f"{e}. Nothing was published."}
        except Exception as e:  # noqa: BLE001  the store or S3 failed; the same decision finishes it
            log({"event": "report_not_finished", "thread": thread, "error": type(e).__name__})
            report_rows.save(self.store, {**row, "decided_by_name": user.name}, self.clock())
            return 502, {"error": "not_finished", "message": "The decision could not be completed "
                         "just now. Send the same decision again."}
        decider = state.get("decided_by")   # the first person who decided, also after a failure
        row.update(status=state.get("approval"), decided_by=decider, decided_at=state.get("decided_at"),
                   decided_by_name=user.name if decider == user.user_id else row.get("decided_by_name"))
        if state.get("published_path"):
            row["report"] = f"{report_key(state)}.html"
        report_rows.save(self.store, row, self.clock())
        log({"event": "report_decided", "thread": thread, "user": user.user_id,
             "decision": row["status"]})
        return 200, row


# --- the report Lambda -----------------------------------------------------------------------

def run_report(thread: str, web: Web, *, db: str | Path, provider: Any = None,
               forecast_store: str | None = None) -> dict[str, Any]:
    """Run one queued report to the gate. Called by the report Lambda (or a test).

    The row written by ``Web.run`` says which skill and who started it; the event carries
    only the thread id, so the worker never trusts a caller for "who". If the thread already
    has a checkpoint (AWS retried after a timeout), it continues from the last saved step.
    """
    from agentic_reporting.approval import is_paused
    from agentic_reporting.graph import (
        ReportRequest,
        build_graph,
        config,
        initial_state,
        preview_key,
        write_preview,
    )
    row = web.store.get(ORG, RUN_KIND, thread) if _ID.fullmatch(thread) else None
    if row is None or row.get("status") not in OPEN:
        log({"event": "report_skipped", "thread": thread, "status": (row or {}).get("status")})
        return row or {"thread": thread, "status": "unknown"}
    name = os.environ.get("LLM_PROVIDER", "").strip().lower()
    why = ("paused by its owner (kill switch)" if not web.enabled else
           "no real model is configured (LLM_PROVIDER)" if provider is None and name in ("", "fake")
           else None)                     # the cloud never drafts with the fake model
    if why:
        row.update(status="failed", error=why)
        report_rows.save(web.store, row, web.clock())
        return row
    row["status"] = "running"
    report_rows.save(web.store, row, web.clock())
    graph = build_graph(web.checkpointer, provider=provider, store=web.store, blobs=web.blobs)
    cfg = config(thread)
    try:
        snap = graph.get_state(cfg)
        if not is_paused(snap):            # a retry may find the run already at the gate
            payload = None if snap.values else initial_state(ReportRequest(
                skill=str(web.skills_root / row["skill"]), db_path=str(db),
                provider=getattr(provider, "name", None) or name, thread=thread,
                started_by=row["started_by"], blob_store=web.blob_url, state_store=web.store_url,
                forecast_store=forecast_store,
                max_llm_calls=int(os.environ.get("REPORT_MAX_LLM_CALLS", "20")),
                max_usd=float(os.environ.get("REPORT_MAX_USD", "0.05"))))
            for _ in graph.stream(payload, cfg, stream_mode="updates", durability="sync"):
                pass
            snap = graph.get_state(cfg)
        if is_paused(snap):
            write_preview(snap.values, web.blobs)
            row.update(status="paused", preview=preview_key(thread), summary=report_rows.summary(snap.values))
        else:
            row.update(status="stopped", error=snap.values.get("stop_reason") or "did not reach the gate")
    except Exception as e:  # noqa: BLE001  record the failure on the row the page reads
        row.update(status="failed", error=f"{type(e).__name__}: {str(e)[:200]}")
    return _ended(web, row)


def _ended(web: Web, row: dict[str, Any]) -> dict[str, Any]:
    """Save how the run ended, log it, and count a run that did not reach the gate. The worker
    itself ends normally, so only this count tells the alarm (``observability.tf``)."""
    report_rows.save(web.store, row, web.clock())
    log({"event": "report_run", "thread": row["thread"], "status": row["status"],
         "summary": row.get("summary"), "error": row.get("error")})
    if row["status"] != "paused":
        from agentic_reporting import metrics
        metrics.count("ReportFailures")
    return row


# --- Lambda wiring -------------------------------------------------------------------------------

_WEB: Web | None = None


def web_from_env() -> Web | None:
    """The cloud ``Web``: DynamoDB state, checkpoints and rate limit, S3 pages. None if not set up.

    ``RATE_LIMIT`` (Terraform sets ``dynamodb://<state table>``) picks the shared limiter;
    unset, the limit is counted in memory.
    """
    e = os.environ
    if not (e.get("STATE_TABLE") and e.get("CHECKPOINT_TABLE") and e.get("BLOB_STORE")):
        return None
    from agentic_reporting.blobs import open_blobs
    from agentic_reporting.checkpoint import checkpointer_for
    from agentic_reporting.ratelimit import open_limiter
    from agentic_reporting.store.dynamodb import DynamoStore
    function = e.get("REPORT_FUNCTION", "")
    stores = WebStores(DynamoStore(e["STATE_TABLE"]),
                       checkpointer_for(f"dynamodb://{e['CHECKPOINT_TABLE']}"),
                       open_blobs(e["BLOB_STORE"]),
                       blob_url=e["BLOB_STORE"], store_url=f"dynamodb://{e['STATE_TABLE']}",
                       limiter=open_limiter())          # $RATE_LIMIT, else in memory
    settings = WebSettings(runs_per_user=int(e.get("REPORT_RUNS_PER_USER", "3")),
                           runs_per_day=int(e.get("REPORT_RUNS_PER_DAY", "20")),
                           enabled=e.get("DEMO_ENABLED", "false").lower() == "true")
    return Web(stores, lambda_invoker(function) if function else _no_worker, settings,
               userinfo=userinfo_from_env())   # None unless Google sign-in is on


def _no_worker(payload: dict[str, Any]) -> None:
    raise RuntimeError("REPORT_FUNCTION is not set")


def _web() -> Web | None:
    global _WEB
    if _WEB is None:
        _WEB = web_from_env()
    return _WEB


def _body(event: dict[str, Any]) -> dict[str, Any] | None:
    """The JSON body as a dict; {} if empty; None if too large or not JSON."""
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        import base64
        raw = base64.b64decode(raw).decode("utf-8", "replace")
    if len(raw) > MAX_BODY:
        return None
    try:
        parsed = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def handle(event: dict[str, Any], get_app: Callable[[], Any], web: Web | None = None) -> dict[str, Any]:
    """One signed-in request: the CloudFront secret, the token's user, then one route."""
    if (refused := origin_refused(event)) is not None:
        return refused
    claims = claims_of(event)
    try:
        user = user_from_claims(claims)
    except NotSignedIn as e:
        return respond(401, {"error": "not_signed_in", "message": f"Please sign in ({e})."})
    web = web or _web()
    if web is None:
        return respond(503, {"error": "not_set_up", "message": "Sign-in is not set up here."})
    if is_google(claims):               # a first name, never the e-mail (names.py, ADR-0028)
        user = with_first_name(user, web.store, bearer_token(event), web.userinfo, now=web.clock())
    method = ((event.get("requestContext") or {}).get("http") or {}).get("method", "GET")
    body: dict[str, Any] | None = {}
    if method == "POST":
        body = _body(event)
        if body is None:
            return respond(400, {"error": "bad_request", "message": "Send a small JSON object."})
    call = WebCall(user=user, method=method, path=event.get("rawPath", ""), body=body)
    return respond(*_route(web, call, get_app))


@dataclass(frozen=True)
class WebCall:
    """One signed-in request that passed the guards: who, the method, the path, the JSON body."""
    user: User
    method: str
    path: str
    body: dict[str, Any]


NOT_FOUND: tuple[int, dict[str, Any]] = (404, {"error": "not_found"})


def _route(web: Web, call: WebCall, get_app: Callable[[], Any]) -> tuple[int, dict[str, Any]]:
    """The route for the call's method and path, run; 404 when none matches."""
    if call.method == "GET":
        return _route_get(web, call)
    if call.method == "POST":
        return _route_post(web, call, get_app)
    return NOT_FOUND


def _route_get(web: Web, call: WebCall) -> tuple[int, dict[str, Any]]:
    """The GET routes: your threads, one thread, your memory, the report runs, one run."""
    if call.path == "/api/me/threads":
        return web.threads(call.user)
    if call.path == "/api/me/memory":
        return web.memory(call.user)
    if call.path == "/api/reports":
        return web.reports(call.user)
    thread = _THREAD.match(call.path)
    if thread:
        return web.thread(call.user, thread.group(1))
    report = _REPORT.match(call.path)
    if report:
        return web.report(call.user, report.group(1))
    return NOT_FOUND


def _route_post(web: Web, call: WebCall, get_app: Callable[[], Any]) -> tuple[int, dict[str, Any]]:
    """The POST routes: a chat turn, a report run, a decision at the gate."""
    if call.path == "/api/me/ask":
        call.body.pop("investigate", None)      # internal: only the AG-UI route sets it
        answer = web.ask(call.user, call.body, get_app())
        from agentic_reporting import tracing
        tracing.flush()
        return answer
    if call.path == "/api/reports/run":
        return web.run(call.user, call.body)
    decision = _DECISION.match(call.path)
    if decision:
        return web.decision(call.user, decision.group(1), call.body)
    return NOT_FOUND


def report_worker(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Handler of the report Lambda (``aref-dev-report``), invoked asynchronously."""
    from agentic_reporting import tracing
    from agentic_reporting.cloud_api import store_from_env
    from agentic_reporting.demo_api import lambda_setup
    thread = event.get("thread") if isinstance(event, dict) else None
    web = _web()
    if not isinstance(thread, str) or web is None:
        log({"event": "report_run", "status": "bad_event"})
        return {"ok": False}
    db = lambda_setup().db                 # the warehouse, copied to /tmp
    cache = store_from_env()               # the forecast store from S3, for forecast sections
    path = cache.current() if cache is not None else None
    row = run_report(thread, web, db=db, forecast_store=str(path) if path else None)
    tracing.flush()
    return {"thread": thread, "status": row.get("status")}
