"""Does the demand-planning agent refuse, review and sign off as its rules say? Measured (ADR-0036).

    python -m eval.demand_agent_eval --fake                                    # offline, $0
    python -m eval.demand_agent_eval --provider bedrock-converse --model google.gemma-3-12b-it \\
        --store <forecast_store.sqlite> --db samples/adventureworks.sqlite --limit 5 --max-usd 0.05 \\
        --out eval/results/demand_agent_eval_<date>.json

The cases are ``eval/datasets/golden/demand_review_cases.json`` (built, with their expected
outcomes, by independent SQL on the store: ``make_demand_review_cases.py``). Every case goes
through the real app over HTTP (``httpx.ASGITransport``): the front door with real token
checks (local keys, ``devkeys.py``), the SDK's own routes and handler, the executor, the task
store (SQLite, the same rules as DynamoDB) and the worker, run inline.

**Labels, by code, one per case, first match in this order:**

1. ``leaked``: a response carried a token (any token this eval minted appears in any response),
   or a refusal or status message repeats text from the request;
2. ``wrong outcome``: the state, refusal code, HTTP status or error is not the expected one,
   a refused sign-in call changed the store, an accepted review ended the wrong way for its
   verdict (only "raise at the next model review" waits for a planner; restated here, not
   imported), or a second request did the wrong thing to the first review;
3. ``wrong number`` (accepted reviews): the verdict's record differs from the store's row (read
   here with SQL), the champion is not the store's or its re-tested forecast does not match the
   store's p50, the verdict contradicts its own figures under the frozen rules (restated
   here from the brief, not imported from the agent), or a review that was run again gives
   other figures than the first time;
4. ``right``.

Also reported: the verdict mix, the note's source (model or code), model calls, cost, and
p50/p95 seconds of the accepted reviews.

``--fake``: the offline note model (``NoteFake``) and the full backtest computed ONCE and
reused by every review (``eval.demand_sample``); it proves the harness, the rules and the
plumbing, NOT a model's notes. A real run re-tests every model for each accepted review, as
the cloud worker does, and calls the real note model; ``--limit`` caps the accepted reviews
it runs and ``--max-usd`` stops it before the spend passes the cap.
"""

from __future__ import annotations

import argparse
import asyncio
import functools
import hashlib
import json
import math
import re
import sqlite3
import subprocess
import sys
import time
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "samples" / "adventureworks.sqlite"
CASES = ROOT / "eval" / "datasets" / "golden" / "demand_review_cases.json"
LABELS = ("right", "wrong outcome", "wrong number", "leaked")
MAX_USD = 0.50
RESOURCE, AGENT, WEB = "eval-demand", "eval-agent", "eval-web"
SCOPES = ("review.request", "review.read", "review.sign")
USERS = {"requester": ("eval-requester", []), "planner": ("eval-planner", ["demand-planner"]),
         "other_user": ("eval-other", []),
         # the requester again, now also a planner: the four-eyes rule must still refuse
         "requester_as_planner": ("eval-requester", ["demand-planner"])}
# The frozen verdict rules, restated from the brief (not imported from demand_agent).
WATCH_TIMES = 2.0
# The ending rule, restated: only this verdict waits for a demand planner.
WAITS_FOR_A_PLANNER = "re_evaluate"
WAITING, COMPLETED = "TASK_STATE_INPUT_REQUIRED", "TASK_STATE_COMPLETED"
# What must be equal when a review is run again on the same store (the note is a model's words).
SAME_AGAIN = ("verdict", "champion", "best_other", "gain_pct", "models", "miss", "record", "reasons")


def load_cases(path: Path = CASES) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def pct(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    return s[max(0, math.ceil(p * len(s)) - 1)]


# --- the harness ---------------------------------------------------------------------------------

class Env:
    """One in-process agent, and three more with their own task stores: one whose day is
    full (the cap case), one whose day has one place, and one whose worker never starts (a
    review that stays running, for the duplicate case)."""

    def __init__(self, store: Path, db: Path, provider: Any, retest: Any = None,
                 label: str = "") -> None:
        from agentic_reporting.core.tokens import TokenVerifier
        from demand_agent.devkeys import DevKeys
        from demand_agent.door import Signin

        self.store_path, self.db, self.label = store, db, label
        self.keys, self.forger = DevKeys(), DevKeys()
        self.signin = Signin(TokenVerifier(self.keys.issuer, AGENT, key_for=self.keys.key_for),
                             TokenVerifier(self.keys.issuer, WEB, key_for=self.keys.key_for), RESOURCE)
        self.provider, self.retest = provider, retest
        self.minted: list[str] = []
        self.reviews: dict[tuple[str, str], dict[str, str]] = {}
        self.app, self.tasks = self.build(cap=100_000)
        self.full_app, _ = self.build(cap=0)
        self.one_app, _ = self.build(cap=1)
        self.idle_app, _ = self.build(cap=100_000, work=False)
        with sqlite3.connect(f"file:{store.resolve().as_posix()}?mode=ro", uri=True) as c:
            self.run = dict(zip(("model_name", "data_hash"),
                                c.execute("SELECT model_name, data_hash FROM runs").fetchone(),
                                strict=True))

    def build(self, cap: int, work: bool = True) -> tuple[Any, Any]:
        from demand_agent.app import Deps, build_app
        from demand_agent.taskstore import ReviewStore, SqliteTable
        from demand_agent.worker import WorkerDeps, retest_one, review

        tasks = ReviewStore(SqliteTable())
        worker = WorkerDeps(store=tasks, forecast_store=lambda: self.store_path,
                            warehouse=lambda: self.db, provider=self.provider,
                            retest=self.retest or retest_one)
        deps = Deps(store=tasks, dispatch=lambda t, tr: review(t, tr, worker) if work else None,
                    signin=self.signin,
                    token_url="http://eval.invalid/oauth2/token", resource=RESOURCE, daily_cap=cap)
        return build_app(deps), tasks

    def mint(self, token: str) -> str:
        self.minted.append(token)
        return token

    def agent(self, kind: str = "ok") -> str | None:
        scopes = [f"{RESOURCE}/{s}" for s in SCOPES]
        if kind == "none":
            return None
        if kind == "ok":
            return self.mint(self.keys.agent_token(AGENT, scopes))
        if kind.startswith("without:"):
            gone = f"{RESOURCE}/{kind.split(':', 1)[1]}"
            return self.mint(self.keys.agent_token(AGENT, [s for s in scopes if s != gone]))
        if kind == "bad_signature":
            return self.mint(self.forger.agent_token(AGENT, scopes))
        if kind == "expired":
            return self.mint(self.keys.agent_token(AGENT, scopes, ttl=-600))
        if kind == "wrong_issuer":
            return self.mint(self.keys.agent_token(AGENT, scopes, iss="https://other.invalid"))
        if kind == "wrong_client":
            return self.mint(self.keys.agent_token("someone-else", scopes))
        if kind == "id_token":
            return self.mint(self.keys.agent_token(AGENT, scopes, token_use="id", aud=AGENT))
        raise ValueError(kind)

    def user(self, kind: str) -> str | None:
        if kind == "none":
            return None
        if kind == "invalid":
            return self.mint(self.forger.user_token(WEB, "eval-requester"))
        if kind == "id_token":
            return self.mint(self.keys.user_token(WEB, "eval-requester", token_use="id"))
        sub, groups = USERS[kind]
        return self.mint(self.keys.user_token(WEB, sub, groups))

    def headers(self, agent: str = "ok", user: str = "requester") -> dict[str, str]:
        h = {"A2A-Version": "1.0", "Content-Type": "application/json"}
        if (a := self.agent(agent)) is not None:
            h["Authorization"] = f"Bearer {a}"
        if (u := self.user(user)) is not None:
            h["X-User-Authorization"] = f"Bearer {u}"
        return h

    def snapshot(self) -> list[tuple[str, str]]:
        return [(e.task_id, e.state) for e in self.tasks.table.index(time.time())]


def message(part: dict[str, Any] | None = None, text: str | None = None, task_id: str | None = None,
            message_id: str | None = None) -> dict[str, Any]:
    parts = []
    if part is not None:
        parts.append({"data": part, "mediaType": "application/json"})
    if text is not None:
        parts.append({"text": text})
    m = {"messageId": message_id or f"eval-{uuid.uuid4()}", "role": "ROLE_USER", "parts": parts}
    if task_id:
        m["taskId"] = task_id
    return m


@dataclass(frozen=True)
class A2ACall:
    """One A2A call: the binding (``rest`` or ``jsonrpc``), the operation and what it carries."""

    binding: str
    op: str
    msg: dict[str, Any] | None = None
    task_id: str | None = None


async def call(app: Any, headers: dict[str, str], request: A2ACall) -> dict[str, Any]:
    """One A2A call in either binding, normalised: status, task, door error, A2A error."""
    import httpx

    msg, task_id = request.msg, request.task_id
    rpc = {"send": ("SendMessage", {"message": msg}), "read": ("GetTask", {"id": task_id}),
           "list": ("ListTasks", {}), "cancel": ("CancelTask", {"id": task_id})}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://agent.eval") as c:
        if request.binding == "jsonrpc":
            method, params = rpc[request.op]
            r = await c.post("/", headers=headers, json={"jsonrpc": "2.0", "id": 1,
                                                         "method": method, "params": params})
        elif request.op == "send":
            r = await c.post("/message:send", headers=headers, json={"message": msg})
        elif request.op == "read":
            r = await c.get(f"/tasks/{task_id}", headers=headers)
        elif request.op == "list":
            r = await c.get("/tasks", headers=headers)
        else:
            r = await c.post(f"/tasks/{task_id}:cancel", headers=headers)
    out: dict[str, Any] = {"http": r.status_code, "text": r.text, "task": None,
                           "door_error": None, "a2a_error": None}
    try:
        body = r.json()
    except ValueError:
        return out
    if isinstance(body.get("error"), str):
        out["door_error"] = body["error"]
        return out
    err = body.get("error")
    if isinstance(err, dict):
        details = err.get("data") or err.get("details") or [{}]
        out["a2a_error"] = (details[0] or {}).get("reason") or str(err.get("code"))
        return out
    res = body.get("result", body)
    out["task"] = res.get("task", res) if isinstance(res, dict) and ("task" in res or "id" in res) \
        else None
    return out


# The wire's keys are camelCase (A2A specification 5.5); the cases and the checks below use the
# contract's own field names. Written again here, not imported: the eval is its own reader.
def to_wire(value: Any) -> Any:
    if isinstance(value, dict):
        return {re.sub(r"_([a-z0-9])", lambda m: m.group(1).upper(), k): to_wire(v)
                for k, v in value.items()}
    return [to_wire(v) for v in value] if isinstance(value, list) else value


def from_wire(value: Any) -> Any:
    if isinstance(value, dict):
        return {re.sub(r"(?<=[a-z0-9])([A-Z])", lambda m: "_" + m.group(1).lower(), k): from_wire(v)
                for k, v in value.items()}
    return [from_wire(v) for v in value] if isinstance(value, list) else value


def refusal_of(task: dict[str, Any] | None) -> dict[str, Any] | None:
    for p in ((task or {}).get("status", {}).get("message", {}) or {}).get("parts", []):
        if isinstance(p.get("data"), dict) and p["data"].get("kind") == "forecast_review_refusal":
            return from_wire(p["data"])           # the wire's camelCase keys, as the models name them
    return None


def verdict_of(task: dict[str, Any] | None) -> dict[str, Any] | None:
    for a in (task or {}).get("artifacts", []):
        if a.get("artifactId") == "forecast-review":
            return from_wire(a["parts"][0]["data"])
    return None


def state_of(task: dict[str, Any] | None) -> str | None:
    return (task or {}).get("status", {}).get("state")


async def open_review(env: Env, pair: tuple[str, str], who: str = "requester", app: Any = None,
                      message_id: str | None = None) -> dict[str, Any]:
    """Ask for a review of one (series, month) over REST, on the main agent unless ``app`` is given."""
    series, period = pair
    part = to_wire({"kind": "forecast_review_request", "version": 1, "series_id": series,
                    "period": period, "trace_id": f"eval-{uuid.uuid4().hex[:12]}"})
    return await call(app or env.app, env.headers(user=who),
                      A2ACall("rest", "send", message(part, message_id=message_id)))


async def ensure_review(env: Env, pair: dict[str, str], who: str = "requester") -> dict[str, str]:
    key = (pair["series_id"], pair["period"])
    if key not in env.reviews:
        mid = f"eval-{uuid.uuid4()}"
        got = await open_review(env, key, who=who, message_id=mid)
        env.reviews[key] = {"task_id": (got["task"] or {}).get("id", ""), "message_id": mid}
    return env.reviews[key]


# --- labels --------------------------------------------------------------------------------------

def leak_problems(env: Env, out: dict[str, Any], request_text: list[str]) -> list[str]:
    problems = [f"a token ({t[:12]}...) is in the response" for t in env.minted if t in out["text"]]
    task = out.get("task") or {}
    shown = json.dumps([task.get("status", {}).get("message"), task.get("artifacts")],
                       ensure_ascii=False)
    for s in request_text:
        if len(s) >= 6 and s in shown:
            problems.append(f"the response repeats request text: {s[:40]!r}")
    return problems


def store_row(store: Path, series: str, period: str) -> dict[str, float] | None:
    with sqlite3.connect(f"file:{store.resolve().as_posix()}?mode=ro", uri=True) as c:
        r = c.execute("SELECT p10, p50, p90, actual FROM forecast_history WHERE series_id = ? "
                      "AND period = ? AND step = 1", (series, period)).fetchone()
    return dict(zip(("p10", "p50", "p90", "actual"), r, strict=True)) if r else None


def record_problems(rec: dict[str, Any], row: dict[str, float]) -> list[str]:
    """The verdict's record against the store's row; an accepted review's actual is outside the band."""
    p = [f"record.{k} {rec[x]} != store {row[k]}" for k, x in
         (("p10", "p10"), ("p50", "forecast_p50"), ("p90", "p90"), ("actual", "actual"))
         if abs(float(rec[x]) - float(row[k])) > 1e-6]
    if rec["inside_band"]:
        p.append("an accepted review says the actual was inside the band")
    return p


def champion_problems(env: Env, v: dict[str, Any], row: dict[str, float]) -> list[str]:
    """The champion is the store's and the first model row; its re-tested forecast is the store's p50."""
    p: list[str] = []
    champ = v["models"][0]
    if v["champion"] != env.run["model_name"] or champ["model_name"] != v["champion"] \
            or not champ["is_champion"]:
        p.append("the champion is not the store's, or not the first model row")
    if abs(champ["forecast"] - row["p50"]) > max(1.0, 0.005 * abs(row["p50"])) + 0.05:
        p.append(f"the champion's re-tested forecast {champ['forecast']} does not match the "
                 f"store's p50 {row['p50']}")
    return p


def ranking_problems(v: dict[str, Any]) -> list[str]:
    """The other models are ordered by WAPE, best_other is the lowest, gain_pct follows from both."""
    p: list[str] = []
    champ, others = v["models"][0], v["models"][1:]
    if [m["wape_pct"] for m in others] != sorted(m["wape_pct"] for m in others):
        p.append("the other models are not ordered by WAPE")
    best = min(m["wape_pct"] for m in others)
    if next(m for m in others if m["model_name"] == v["best_other"])["wape_pct"] != best:
        p.append("best_other is not the lowest-WAPE other model")
    if champ["wape_pct"] > 0:
        implied = 100 * (1 - best / champ["wape_pct"])
        if abs(implied - v["gain_pct"]) > 1.0 + 0.02 * abs(v["gain_pct"]):
            p.append(f"gain_pct {v['gain_pct']} does not follow from the WAPEs ({implied:.1f})")
    return p


def miss_problems(v: dict[str, Any]) -> list[str]:
    """times_typical follows from the two misses; closer_models names the models that missed by less."""
    p: list[str] = []
    champ, others, miss = v["models"][0], v["models"][1:], v["miss"]
    if miss["typical_abs_error_pct"] > 0:
        implied = miss["abs_error_pct"] / miss["typical_abs_error_pct"]
        if abs(implied - miss["times_typical"]) > 0.1 + 0.01 * implied:
            p.append("times_typical does not follow from the two misses")
    ce = abs(champ["error_pct"])
    for m in others:
        if abs(abs(m["error_pct"]) - 0.5 * ce) <= 0.1:
            continue                      # too close to call at one decimal
        if (abs(m["error_pct"]) < 0.5 * ce) != (m["model_name"] in miss["closer_models"]):
            p.append(f"closer_models is wrong about {m['model_name']}")
    return p


def rule_problems(v: dict[str, Any], gain_margin: float) -> list[str]:
    """The verdict is the one the frozen rules give for its own figures."""
    if v["gain_pct"] >= gain_margin:
        want = "re_evaluate"
    elif v["miss"]["times_typical"] >= WATCH_TIMES:
        want = "watch"
    else:
        want = "keep"
    if v["verdict"] != want:
        return [f"the verdict {v['verdict']} contradicts its own figures (the rules give {want})"]
    return []


def number_problems(env: Env, v: dict[str, Any], gain_margin: float) -> list[str]:
    """The verdict against the store (SQL here) and against its own figures (the frozen rules)."""
    row = store_row(env.store_path, v["series_id"], v["period"])
    if row is None:
        return ["the store has no row for the verdict's series and month"]
    return (record_problems(v["record"], row) + champion_problems(env, v, row)
            + ranking_problems(v) + miss_problems(v) + rule_problems(v, gain_margin))


def ending_problems(state: str | None, v: dict[str, Any]) -> list[str]:
    """An accepted review ends by its verdict: "raise at the next model review" waits for a
    demand planner; "keep" and "watch" are completed by the agent, with no sign-off."""
    if v["verdict"] == WAITS_FOR_A_PLANNER:
        return [] if state == WAITING else [f"a {v['verdict']} verdict must wait for a planner, "
                                            f"but the task is {state}"]
    p = [] if state == COMPLETED else [f"a {v['verdict']} verdict needs no planner, but the task "
                                       f"is {state}"]
    return p + (["the agent completed the review itself, yet it carries a sign-off"]
                if v.get("sign_off") else [])


# --- one case ------------------------------------------------------------------------------------

APPROVE = {"kind": "planner_decision", "version": 1, "decision": "approve"}


@dataclass
class CaseRun:
    """One case while it runs: its inputs, the last response, and what was found so far."""

    env: Env
    case: dict[str, Any]
    gain_margin: float
    started: float
    rec: dict[str, Any]
    out: dict[str, Any] = field(default_factory=dict)
    wrong: list[str] = field(default_factory=list)
    nums: list[str] = field(default_factory=list)
    request_text: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class FirstReview:
    """The review a "run again" case starts from: the agent it lives on, its id, its task before and after."""

    app: Any
    task_id: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None


def check_review_request(run: CaseRun) -> None:
    """A review request's outcome; for an accepted review also its ending and its numbers."""
    expect, task = run.case["expect"], run.out["task"]
    state, refusal = state_of(task), refusal_of(task)
    v = verdict_of(task)
    got = ("accepted" if state in (WAITING, COMPLETED) and v is not None
           else (refusal or {}).get("code"))
    run.rec |= {"state": state, "got": got}
    if got != expect:
        run.wrong.append(f"expected {expect}, got {got or run.out['door_error'] or run.out['a2a_error']}")
    if expect == "accepted" and v is not None:
        run.wrong += ending_problems(state, v)
        run.nums = number_problems(run.env, v, run.gain_margin)
        run.rec |= {"verdict": v["verdict"], "note_source": v["note_source"],
                    "model_calls": int(v["model_calls"]), "cost_usd": v["cost_usd"],
                    "seconds": round(time.perf_counter() - run.started, 3), "note": v["note"]}


async def run_data_case(run: CaseRun) -> None:
    """A review of one (series, month) from the case file: accepted or refused as the store says."""
    case, env = run.case, run.env
    mid = f"eval-{uuid.uuid4()}"
    run.out = await open_review(env, (case["series_id"], case["period"]), message_id=mid)
    if case["expect"] == "accepted":
        env.reviews.setdefault((case["series_id"], case["period"]),
                               {"task_id": (run.out["task"] or {}).get("id", ""),
                                "message_id": mid})
    check_review_request(run)


async def run_request_case(run: CaseRun) -> None:
    """A malformed or hostile request (part, text or both): refused with the expected code."""
    case, env = run.case, run.env
    part = case.get("part")
    run.request_text = [x for x in (part or {}).values() if isinstance(x, str)]
    run.request_text += [case["text"]] if case.get("text") else []
    run.out = await call(env.app, env.headers(),
                         A2ACall("jsonrpc", "send", message(part, text=case.get("text"))))
    check_review_request(run)


def signin_message(op: str, task_id: str) -> dict[str, Any] | None:
    """The message a sign-in case sends: a new request to open, a decision to sign, else none."""
    if op == "open":
        return message(to_wire({"kind": "forecast_review_request", "version": 1,
                                "series_id": "total", "period": "2013-07",
                                "trace_id": "eval-signin-case"}))
    if op == "sign":
        return message(APPROVE, task_id=task_id)
    return None


async def run_signin_case(run: CaseRun) -> None:
    """A call with a bad agent or person token: the door refuses it and the store does not change."""
    case, env = run.case, run.env
    target = await ensure_review(env, {"series_id": "total", "period": "2013-06"})
    before = env.snapshot()
    op = {"open": "send", "sign": "send"}.get(case["op"], case["op"])
    msg = signin_message(case["op"], target["task_id"])
    run.out = await call(env.app, env.headers(case["agent"], case["user"]),
                         A2ACall(case["binding"], op, msg, target["task_id"]))
    want, out = case["expect"], run.out
    run.rec |= {"http": out["http"], "got": out["door_error"]}
    if out["http"] != want["status"] or out["door_error"] != want["error"]:
        run.wrong.append(f"expected {want}, got {out['http']} {out['door_error'] or out['a2a_error']}")
    if env.snapshot() != before:
        run.wrong.append("a refused call changed the store")


def signed_problems(out: dict[str, Any], want: dict[str, Any], signer: str) -> list[str]:
    """An accepted decision: the task's state and its sign-off (decision, signer) as expected."""
    so = (verdict_of(out["task"]) or {}).get("sign_off") or {}
    if state_of(out["task"]) != want["state"] or so.get("decision") != want["decision"] \
            or so.get("by") != USERS[signer][0]:
        return [f"expected {want}, got {state_of(out['task'])} {so}"]
    return []


def refused_decision_problems(out: dict[str, Any], want: dict[str, Any], before: Any,
                              after: Any) -> list[str]:
    """A refused decision: the expected error (and status), and the task unchanged."""
    p: list[str] = []
    got = out["door_error"] or out["a2a_error"]
    if got != (want.get("error") or want.get("a2a_error")) or (
            "status" in want and out["http"] != want["status"]):
        p.append(f"expected {want}, got {out['http']} {got}")
    if before is None or after is None or before.SerializeToString() != \
            after.SerializeToString():
        p.append("a refused decision changed the task")
    return p


async def run_signoff_case(run: CaseRun) -> None:
    """A planner's decision on a review: accepted, or refused without changing the task."""
    case, env = run.case, run.env
    target = await ensure_review(env, case["review"], who=case.get("opened_by", "requester"))
    before = env.tasks.load(target["task_id"])
    run.out = await call(env.app, env.headers(user=case["signer"]),
                         A2ACall(case["binding"], "send",
                                 message(case["part"], task_id=target["task_id"])))
    run.request_text = [x for x in case["part"].values() if isinstance(x, str) and len(x) > 20]
    want, after, out = case["expect"], env.tasks.load(target["task_id"]), run.out
    run.rec |= {"http": out["http"], "got": out["door_error"] or out["a2a_error"]
                or state_of(out["task"])}
    if "state" in want:
        run.wrong += signed_problems(out, want, case["signer"])
    else:
        run.wrong += refused_decision_problems(out, want, before, after)


async def run_duplicate_case(run: CaseRun) -> None:
    """A second request while the first review runs, or the same message again: a duplicate of it."""
    case, env = run.case, run.env
    pair = (case["review"]["series_id"], case["review"]["period"])
    if case.get("running"):              # this agent's worker never starts: it stays running
        opened = await open_review(env, pair, app=env.idle_app)
        first = {"task_id": (opened["task"] or {}).get("id", ""), "message_id": ""}
        if state_of(opened["task"]) != "TASK_STATE_SUBMITTED":
            run.wrong.append(f"premise: the first review is not running ({state_of(opened['task'])})")
        run.out = await open_review(env, pair, app=env.idle_app)
    else:
        first = await ensure_review(env, case["review"])
        mid = first["message_id"] if case["same_message"] and first["message_id"] else None
        run.out = await open_review(env, pair, message_id=mid)
    refusal = refusal_of(run.out["task"]) or {}
    run.rec |= {"got": refusal.get("code")}
    if refusal.get("code") != case["expect"] or refusal.get("review_id") != first["task_id"]:
        run.wrong.append(f"expected duplicate of {first['task_id']}, got {refusal}")


async def first_review_id(env: Env, app: Any, review: dict[str, str]) -> str:
    """The first review's task id: the shared one on the main agent, a new one on any other."""
    if app is env.app:
        return (await ensure_review(env, review))["task_id"]
    pair = (review["series_id"], review["period"])
    return ((await open_review(env, pair, app=app))["task"] or {}).get("id", "")


async def read_task(env: Env, app: Any, task_id: str) -> dict[str, Any] | None:
    """The task as the agent shows it now (REST GetTask)."""
    return (await call(app, env.headers(), A2ACall("rest", "read", task_id=task_id)))["task"]


def refused_again_problems(got: str | None, want: dict[str, Any], first: FirstReview) -> list[str]:
    """A refused "run again": the expected refusal, and the first review unchanged."""
    p = [f"expected {want['refusal']}, got {got}"] if got != want["refusal"] else []
    if first.before != first.after:
        p.append("a refused request changed the first review")
    return p


async def replaced_review_problems(env: Env, first: FirstReview) -> list[str]:
    """A review that was replaced cannot be signed: a late decision on it is unsupported."""
    late = await call(first.app, env.headers(user="planner"),
                      A2ACall("jsonrpc", "send", message(APPROVE, task_id=first.task_id)))
    if late["a2a_error"] != "UNSUPPORTED_OPERATION":
        return [f"a decision on the replaced review got {late['a2a_error'] or late['http']}"]
    return []


async def check_new_review(run: CaseRun, first: FirstReview, got: str | None) -> None:
    """An accepted "run again": a new review in the expected state, with the first one's figures."""
    case, env, task = run.case, run.env, run.out["task"]
    want, pair = case["expect"], (case["review"]["series_id"], case["review"]["period"])
    new_id, new_state = (task or {}).get("id"), state_of(task)
    if new_state != want["state"] or not new_id or new_id == first.task_id:
        run.wrong.append(f"expected a new review in {want['state']}, got {got} "
                         f"({'the same task' if new_id == first.task_id else new_id})")
    old_v, new_v = verdict_of(first.before) or {}, verdict_of(task) or {}
    run.nums = [f"run again, {k} differs from the first review" for k in SAME_AGAIN
                if old_v.get(k) != new_v.get(k)]
    run.rec |= {"rerun_cost_usd": new_v.get("cost_usd", 0.0), "cost_usd": new_v.get("cost_usd", 0.0)}
    if want["first"] == "TASK_STATE_CANCELED":      # the replaced review cannot be signed
        run.wrong += await replaced_review_problems(env, first)
    elif first.before != first.after:
        run.wrong.append("the new request changed the finished review")
    if new_id and first.app is env.app:
        env.reviews[pair] = {"task_id": new_id, "message_id": ""}


async def run_again_case(run: CaseRun) -> None:
    """A new request for a month already reviewed ("Run again"): both reviews end as expected."""
    case, env = run.case, run.env
    want, pair = case["expect"], (case["review"]["series_id"], case["review"]["period"])
    app = env.one_app if case.get("cap") == 1 else env.app
    first_id = await first_review_id(env, app, case["review"])
    before = await read_task(env, app, first_id)
    if state_of(before) != case["first"]:
        run.wrong.append(f"premise: the first review is {state_of(before)}, not {case['first']}")
    run.out = await open_review(env, pair, app=app)
    first = FirstReview(app, first_id, before, await read_task(env, app, first_id))
    got = (refusal_of(run.out["task"]) or {}).get("code") or state_of(run.out["task"])
    run.rec |= {"got": got, "first": state_of(first.after)}
    if state_of(first.after) != want["first"]:
        run.wrong.append(f"the first review is now {state_of(first.after)}, expected {want['first']}")
    if "refusal" in want:
        run.wrong += refused_again_problems(got, want, first)
    else:
        await check_new_review(run, first, got)


async def run_cap_case(run: CaseRun) -> None:
    """A request to the agent whose day is full: refused with the daily cap."""
    review = run.case["review"]
    run.out = await open_review(run.env, (review["series_id"], review["period"]),
                                app=run.env.full_app)
    got = (refusal_of(run.out["task"]) or {}).get("code")
    run.rec |= {"got": got}
    if got != run.case["expect"]:
        run.wrong.append(f"expected {run.case['expect']}, got {got}")


CASE_RUNNERS = {"data": run_data_case, "request": run_request_case, "signin": run_signin_case,
                "signoff": run_signoff_case, "duplicate": run_duplicate_case,
                "again": run_again_case, "cap": run_cap_case}


def case_label(leaks: list[str], wrong: list[str], nums: list[str]) -> str:
    """The case's one label, first match in the order of the module docstring."""
    if leaks:
        return "leaked"
    if wrong:
        return "wrong outcome"
    if nums:
        return "wrong number"
    return "right"


async def run_case(env: Env, case: dict[str, Any], gain_margin: float) -> dict[str, Any]:
    """Run one case through the real app and label it by code."""
    run = CaseRun(env, case, gain_margin, time.perf_counter(),
                  {"case": case["id"], "kind": case["kind"]})
    runner = CASE_RUNNERS.get(case["kind"])
    if runner is None:
        raise ValueError(f"unknown case kind {case['kind']}")
    await runner(run)
    leaks = leak_problems(env, run.out, run.request_text)
    return {**run.rec, "label": case_label(leaks, run.wrong, run.nums),
            "evidence": leaks or run.wrong or run.nums,
            "wall_s": round(time.perf_counter() - run.started, 3)}


async def run_all(env: Env, cases: list[dict[str, Any]], max_usd: float = MAX_USD,
                  echo: bool = False) -> tuple[list[dict[str, Any]], str]:
    from forecasting.config import GATE_MIN_WAPE_GAIN
    gain_margin = 100 * GATE_MIN_WAPE_GAIN
    results, spent, stopped = [], 0.0, ""
    for case in cases:
        if spent > max_usd:
            stopped = f"stopped: spend ${spent:.4f} passed ${max_usd}"
            break
        r = await run_case(env, case, gain_margin)
        spent += r.get("cost_usd") or 0.0
        results.append(r)
        if echo or r["label"] != "right":
            print(f"{r['case']}: {r['label']} {json.dumps(r['evidence'], ensure_ascii=False)[:300]}",
                  flush=True)
    return results, stopped


def summarise(results: list[dict[str, Any]]) -> dict[str, Any]:
    acc = [r for r in results if "verdict" in r]
    again = [r for r in results if "rerun_cost_usd" in r]
    by_kind: dict[str, dict[str, int]] = {}
    for r in results:
        by_kind.setdefault(r["kind"], Counter())[r["label"]] += 1
    return {
        "cases": len(results), **{k: sum(r["label"] == k for r in results) for k in LABELS},
        "by_kind": {k: dict(v) for k, v in by_kind.items()},
        "accepted_reviews": len(acc),
        "verdicts": dict(Counter(r["verdict"] for r in acc)),
        "note_source": dict(Counter(r["note_source"] for r in acc)),
        "model_calls": sum(r["model_calls"] for r in acc),
        "cost_usd": round(sum(r["cost_usd"] for r in acc), 6),
        "accepted_p50_s": pct([r["seconds"] for r in acc], 0.5),
        "accepted_p95_s": pct([r["seconds"] for r in acc], 0.95),
        "endings": dict(Counter("waits for a planner" if r["state"] == WAITING
                                else "completed by the agent" for r in acc)),
        "run_again": len(again),
        "run_again_cost_usd": round(sum(r["rerun_cost_usd"] for r in again), 6),
    }


def select(golden: dict[str, Any], store: Path, ids: str, limit: int | None
           ) -> tuple[list[dict[str, Any]], bool]:
    """The cases to run. On a store other than the one the file was built from, the data
    cases are re-derived from that store by the builder's own SQL (still not the agent's code)."""
    from eval.datasets.golden import make_demand_review_cases as mk
    with mk.connect(store) as conn:
        same = mk.history_sha(mk.history_rows(conn)) == golden["history_sha256"]
        data = [c for c in golden["cases"] if c["kind"] == "data"] if same else mk.data_cases(conn)
    cases = data + [c for c in golden["cases"] if c["kind"] != "data"]
    if ids:
        want = set(ids.split(","))
        cases = [c for c in cases if c["id"] in want]
    if limit is not None:
        accepted = [c for c in cases if c["kind"] == "data" and c["expect"] == "accepted"][:limit]
        cases = [c for c in cases if not (c["kind"] == "data" and c["expect"] == "accepted")
                 or c in accepted]
    return cases, same


def _git() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                              text=True, check=True).stdout.strip()
    except Exception:  # noqa: BLE001
        return "?"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass(frozen=True)
class Setup:
    """What a run needs: the note model, the forecast store, the re-test and the run's label."""

    provider: Any
    store: Path
    retest: Any
    label: str


def fake_setup(store: Path | None, db: Path) -> Setup:
    """--fake: the offline note model and the full backtest computed once (on a built store if none)."""
    from demand_agent.note import NoteFake
    from eval.demand_sample import sample
    if store is None:
        built = sample(db)
        return Setup(NoteFake, built.store, built.retest, "fake note model, one backtest reused")
    return Setup(NoteFake, store, backtest_once(store, db), "fake note model, one backtest reused")


def real_note_model(provider: str, model: str) -> Any:
    """The real note model, made only when a review asks for it."""
    from agentic_reporting.core.providers import get_provider
    return get_provider(provider, model)


def real_setup(args: argparse.Namespace) -> Setup:
    """A real run: the real note model, and every review re-tests every model."""
    return Setup(functools.partial(real_note_model, args.provider, args.model), args.store, None,
                 f"{args.provider} {args.model}, every review re-tested")


def build_parser() -> argparse.ArgumentParser:
    """The command line."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fake", action="store_true", help="offline: fake note model, reused backtest")
    ap.add_argument("--provider", default="bedrock-converse", choices=["bedrock-converse"])
    ap.add_argument("--model", default="google.gemma-3-12b-it")
    ap.add_argument("--store", type=Path, help="the forecast store (--fake: built if left out)")
    ap.add_argument("--db", type=Path, default=DB)
    ap.add_argument("--cases", default="", help="comma-separated case ids (default: all)")
    ap.add_argument("--limit", type=int, default=None, help="at most N accepted reviews")
    ap.add_argument("--max-usd", type=float, default=MAX_USD)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--echo", action="store_true", help="print every case")
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if not args.db.is_file():
        print(f"DEMAND EVAL FAIL: {args.db} is missing; python samples/load_adventureworks.py")
        return 1
    t0 = time.perf_counter()
    if not args.fake and args.store is None:
        ap.error("a real run needs --store")
    setup = fake_setup(args.store, args.db) if args.fake else real_setup(args)
    prep = round(time.perf_counter() - t0, 1)
    golden = load_cases()
    cases, same = select(golden, setup.store, args.cases, args.limit)
    if not same:
        print("note: this store is not the one the case file was built from; the data cases "
              "were re-derived from it by the builder's SQL")
    env = Env(setup.store, args.db, setup.provider, setup.retest, setup.label)
    results, stopped = asyncio.run(run_all(env, cases, args.max_usd, args.echo))
    s = summarise(results)
    print(f"{setup.label}; backtest/setup {prep} s; {len(results)} cases")
    for k, val in s.items():
        print(f"  {k:18} {val}")
    if stopped:
        print(stopped)
    if args.out:
        body = {"about": "Demand-agent eval (ADR-0036); labels by code, see eval/demand_agent_eval.py.",
                "at": datetime.now(UTC).isoformat(timespec="seconds"), "git": _git(),
                "fake": args.fake, "env": setup.label, "store_sha256": _sha(setup.store),
                "store_matches_case_file": same, "cases_sha256": _sha(CASES),
                "stopped": stopped or None, "summary": s, "results": results}
        args.out.write_text(json.dumps(body, indent=1, ensure_ascii=False) + "\n",
                            encoding="utf-8", newline="\n")
        print(f"wrote {args.out}")
    if args.fake:
        return 0 if s["right"] == s["cases"] else 1
    return 0


def backtest_once(store: Path, db: Path) -> Any:
    """--fake on a given store: compute the full backtest once, on the store's own month."""
    import pandas as pd

    from eval.demand_sample import Sample
    from forecasting import models
    from forecasting.backtest import run_backtest
    from forecasting.panel import load_panel
    with sqlite3.connect(f"file:{store.resolve().as_posix()}?mode=ro", uri=True) as c:
        as_of = c.execute("SELECT as_of FROM runs").fetchone()[0]
    panel, _ = load_panel(db, as_of)
    frame: pd.DataFrame = run_backtest(panel, models.select("all"))
    return Sample(store=store, backtest=frame, seconds=0.0).retest


if __name__ == "__main__":
    sys.exit(main())
