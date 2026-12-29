"""Smoke test of a deployed stack: three or four questions through the real API, checked.

    python infra/smoke.py https://dxxxxxxxx.cloudfront.net
    python infra/smoke.py https://dxxxxxxxx.cloudfront.net --no-forecast   # before a store exists

Runs only when given a URL; it costs three to eight model calls (well under $0.01). The graph
question (ADR-0030) is asked only when ``/api/health`` reports a knowledge graph.
Standard library only. Exit code 0 = every check passed, 1 = something failed (it says what).

``--expect-service``: the API must be answered by the agent service image (ADR-0029), which
stamps every /api response with an ``x-request-id`` header; the zip function never sends one.

Checks, per question: HTTP 200, status "answered", the expected route, and numbers present
(rows, or digits in the text). The forecast answer must also carry p10/p50/p90 columns and
its provenance (the run that made it). The cost per answer is printed from the response.

``--site`` (ADR-0031, the React console; needs ``web/csp.json`` from the same commit):
  * the page: ``/`` serves the app (its root element and a hashed script), a screen path
    (``/cases/<id>``, ``/ask``, ``/reports/<id>`` and the others) and ``/?q=`` serve the same
    index.html (the path function),
    ``/privacy.html``, ``/config.json`` and ``/report-frame.html`` still answer, a hashed asset is
    cached for a year;
  * headers: the strict CSP on ``/`` (web/csp.json's directives; connect-src may add the sign-in
    origin), the viewer's own CSP on ``/report-frame.html``, and NO page CSP on ``/api/*``;
  * old addresses (ADR-0031's table): every signed-in route answers 401 without a token (a missing
    route would be 404); ``/api/me/agui`` reaches the service (401). (``/api/ask/stream`` is not
    one: API Gateway never had a route for it, so it was never a public address);
  * the stream: ``POST /api/agui`` returns AG-UI events, RUN_STARTED first and RUN_FINISHED last,
    and at least one STEP_STARTED arrives well BEFORE the stream ends, so the steps were not
    held back and sent in one piece. Time to the first event, to the first step and the total
    are printed (and appended to ``--summary``, GitHub's job summary).
This adds one model call (the stream question).

  * an investigation (ADR-0035): the first "Investigate" chip on ``POST /api/agui`` with
    ``forwardedProps.progress = "1"``: sub-agent events, at least one ``working`` snapshot that
    holds the plan, and a final snapshot with status ``answered``, a plan block and at least two
    findings, and no task of the plan in status ``failed`` (an answer that hides a failed agent
    is not a pass). Investigations switched off (``INVESTIGATE_ENABLED=0``) are reported as "off", not
    as a failure: ``/api/health`` says so in ``investigate.enabled`` when the service sends that
    field; without it, an answer that did not take the investigation route counts as off. When
    health says on, an answer by any other route is a failure, named as such. This
    adds one investigation (about nine model calls, under $0.01 on DeepSeek V3.2).
The old stream check above is unchanged: it sends no ``progress`` and expects today's stream.

``--demand <agent url>`` (ADR-0036, the demand-planning agent over A2A; the Terraform output
``demand_agent_url``). With no credentials, it proves three things:
  * ``GET <agent url>/.well-known/agent-card.json`` answers 200 JSON whose skills name
    ``review-forecast`` (the card is public: that is how another agent finds it);
  * a task call with no token (JSON-RPC ``GetTask`` with header ``A2A-Version: 1.0``) answers 401:
    the front door refuses before it reads anything;
  * through the sales assistant, ``GET <site>/api/reviews?series_id=total&period=2013-06``
    answers 200 JSON with ``"available": true`` (the route exists and the feature is on).
Only those facts are checked; the rest of each body belongs to the agent's and the service's code.
No model is called.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

QUESTIONS = [
    ("company total", "What were sales in 2013?", "sql"),
    ("two periods", "What was the profit on Mountain Bikes this quarter vs last year?", "sql"),
    ("forecast", "What is the forecast for Bikes in Germany next quarter?", "forecast"),
    ("knowledge graph", "Which states or provinces roll up to the Europe territory group?", "graph"),
]


def call(url: str, body: dict | None = None, timeout: float = 35.0) -> tuple[int, dict]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST" if body is not None else "GET",
                                 headers={"content-type": "application/json",
                                          "user-agent": "aref-smoke"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except ValueError:
            return e.code, {}


def served_by_service(url: str, timeout: float = 35.0) -> bool:
    """True when the response carries the service's ``x-request-id`` (ADR-0029)."""
    req = urllib.request.Request(url, headers={"user-agent": "aref-smoke"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return bool(r.headers.get("x-request-id"))
    except urllib.error.HTTPError as e:
        return bool(e.headers.get("x-request-id"))


def problems(a: dict, route: str) -> list[str]:
    out = []
    if a.get("status") != "answered":
        out.append(f"status {a.get('status')!r}: {str(a.get('text'))[:200]}")
    if a.get("route") != route:
        out.append(f"route {a.get('route')!r}, expected {route!r}")
    if not a.get("rows") and not re.search(r"\d", a.get("text") or ""):
        out.append("no numbers in the answer")
    if route == "forecast" and a.get("status") == "answered":
        if not {"p10", "p50", "p90"} <= set(a.get("columns") or []):
            out.append(f"forecast columns {a.get('columns')}")
        if not (a.get("forecast_meta") or {}).get("run_id"):
            out.append("forecast has no provenance (run_id)")
    return out


# --- the page, its headers and the stream (ADR-0031) ---------------------------------------------

ROOT = Path(__file__).resolve().parent.parent
SIGNED_IN_ROUTES = [  # ADR-0031's "addresses that must not change": without a token, 401 (never 404)
    ("POST", "/api/me/ask"), ("GET", "/api/me/threads"), ("GET", "/api/me/threads/smoke-none"),
    ("GET", "/api/me/memory"), ("POST", "/api/reports/run"), ("GET", "/api/reports"),
    ("GET", "/api/reports/smoke-none"), ("POST", "/api/reports/smoke-none/decision"),
]
STREAM_GAP_S = 0.2   # a buffered reply delivers every event within a few milliseconds of the last


def fetch(url: str, method: str = "GET", body: dict | None = None,
          headers: dict[str, str] | None = None, timeout: float = 35.0) -> tuple[int, dict[str, str], bytes]:
    """Status, lower-cased headers and body; never raises on an HTTP error status."""
    data = None if body is None else json.dumps(body).encode("utf-8")
    h = {"user-agent": "aref-smoke", **({"content-type": "application/json"} if body is not None else {}),
         **(headers or {})}
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def load_csp(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def csp_problems(header: str | None, want: list[str], where: str) -> list[str]:
    """Every directive of web/csp.json, verbatim; connect-src may name more origins (sign-in)."""
    if not header:
        return [f"{where}: no Content-Security-Policy header"]
    got = [d.strip() for d in header.split(";") if d.strip()]
    out = []
    for d in want:
        if d.startswith("connect-src "):
            if not any(g == d or g.startswith(d + " ") for g in got):
                out.append(f"{where}: CSP has no {d!r}")
        elif d not in got:
            out.append(f"{where}: CSP lacks {d!r}")
    if len(got) != len(want):
        out.append(f"{where}: CSP has {len(got)} directives, web/csp.json {len(want)}")
    return out


def json_has_key(body: bytes, key: str) -> bool:
    """True if the body is JSON that holds ``key``; False if it is not JSON."""
    try:
        return key in json.loads(body)
    except ValueError:
        return False


def screen_path_problems(base: str, root: bytes) -> list[str]:
    """Every screen path and ``/?q=`` must serve the same index.html as ``/``."""
    out = []
    for path in ["/cases", "/cases/smoke-none", "/approvals", "/agents", "/ops", "/quality", "/ask", "/chat",
                 "/investigate", "/reports/smoke-none", "/?q=" + urllib.parse.quote("Sales in 2013?")]:
        c, _, b = fetch(base + path)
        if c != 200 or b != root:
            out.append(f"{path}: HTTP {c}, {'same' if b == root else 'not the same'} page as /")
    return out


def static_file_problems(base: str, csp: dict) -> list[str]:
    """The privacy page, the sign-in settings and the report viewer (with its own CSP)."""
    out = []
    c, _, b = fetch(base + "/privacy.html")
    if c != 200 or b"rivacy" not in b:
        out.append(f"/privacy.html: HTTP {c}")
    c, _, b = fetch(base + "/config.json")
    if not (c == 200 and json_has_key(b, "env")):
        out.append(f"/config.json: HTTP {c}, not the sign-in settings")
    c, hh, _ = fetch(base + csp["viewer_path"])
    if c != 200:
        out.append(f"{csp['viewer_path']}: HTTP {c}")
    out += csp_problems(hh.get("content-security-policy"), csp["viewer"], csp["viewer_path"])
    return out


def asset_cache_problems(base: str, text: str) -> list[str]:
    """The page's hashed script must be cached for a year (``immutable``)."""
    asset = re.search(r'src="(/assets/[^"]+\.js)"', text)
    if not asset:
        return []
    c, hh, _ = fetch(base + asset.group(1))
    if c != 200 or "immutable" not in hh.get("cache-control", ""):
        return [f"{asset.group(1)}: HTTP {c}, cache-control {hh.get('cache-control')!r}"]
    return []


def api_problems(base: str) -> list[str]:
    """No page CSP on ``/api/*``, and the public Operations summary answers."""
    out = []
    _, hh, _ = fetch(base + "/api/health")
    if "script-src" in hh.get("content-security-policy", ""):
        out.append("/api/health: carries the page's CSP; the API's headers must stay as they were")
    c, _, b = fetch(base + "/api/ops")          # the public Operations page's data (ops.py)
    if not (c == 200 and json_has_key(b, "available")):
        out.append(f"/api/ops: HTTP {c}, not the Operations summary")
    return out


def page_problems(base: str, csp: dict) -> list[str]:
    out: list[str] = []
    code, h, root = fetch(base + "/")
    text = root.decode("utf-8", "replace")
    if code != 200 or "text/html" not in h.get("content-type", ""):
        return [f"/: HTTP {code} {h.get('content-type')}"]
    if 'id="root"' not in text or not re.search(r'<script[^>]+src="/assets/[^"]+\.js"', text):
        out.append("/: not the React app (no root element or no /assets/ script)")
    out += csp_problems(h.get("content-security-policy"), csp["app"], "/")
    out += screen_path_problems(base, root)
    out += static_file_problems(base, csp)
    out += asset_cache_problems(base, text)
    out += api_problems(base)
    return out


def old_route_problems(base: str, stream: bool = True) -> list[str]:
    out = []
    for method, path in SIGNED_IN_ROUTES:
        c, _, b = fetch(base + path, method, body={} if method == "POST" else None)
        if c != 401:
            out.append(f"{method} {path}: HTTP {c} without a token, expected 401 ({b[:80]!r})")
    if not stream:
        return out
    c, h, _ = fetch(base + "/api/me/agui", "POST", agui_input("What were sales in 2013?"),
                    headers={"authorization": "Bearer not-a-token"})
    if c != 401 or not h.get("x-request-id"):
        out.append(f"POST /api/me/agui with a bad token: HTTP {c} (expected 401 from the service)")
    return out


def agui_input(question: str, props: dict | None = None) -> dict:
    run = f"smoke-{int(time.time())}"
    return {"threadId": run, "runId": run, "state": {}, "tools": [], "context": [],
            "forwardedProps": props or {}, "messages": [{"id": "u1", "role": "user", "content": question}]}


def read_agui(base: str, question: str, timeout: float = 120.0, props: dict | None = None,
              events: list[dict] | None = None) -> tuple[int, str, list[tuple[float, str]], float]:
    """POST /api/agui and read the stream line by line as it arrives: (status, content type,
    [(seconds since the request, event type or ':keepalive')], total seconds). ``events``, when
    given, also receives every parsed event, whole."""
    data = json.dumps(agui_input(question, props)).encode("utf-8")
    req = urllib.request.Request(base + "/api/agui", data=data, method="POST", headers={
        "content-type": "application/json", "accept": "text/event-stream", "user-agent": "aref-smoke"})
    t0 = time.perf_counter()
    seen: list[tuple[float, str]] = []
    try:
        r = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("content-type", ""), [], time.perf_counter() - t0
    with r:
        while True:
            line = r.readline()
            if not line:
                break
            now = time.perf_counter() - t0
            line = line.strip()
            if line.startswith(b":"):
                seen.append((now, ":keepalive"))
            elif line.startswith(b"data:"):
                try:
                    ev = json.loads(line[5:])
                    seen.append((now, str(ev.get("type"))))
                    if events is not None:
                        events.append(ev)
                except ValueError:
                    seen.append((now, "?"))
        return r.status, r.headers.get("content-type", ""), seen, time.perf_counter() - t0


def stream_problems(status: int, ctype: str, seen: list[tuple[float, str]]) -> tuple[list[str], str]:
    """The stream must be AG-UI and must arrive in pieces. Returns (problems, one-line timing)."""
    events = [(t, e) for t, e in seen if e != ":keepalive"]
    if status != 200 or "text/event-stream" not in ctype:
        return [f"POST /api/agui: HTTP {status} {ctype}"], ""
    if not events:
        return ["POST /api/agui: no events"], ""
    out = []
    types = [e for _, e in events]
    if types[0] != "RUN_STARTED" or types[-1] != "RUN_FINISHED":
        out.append(f"POST /api/agui: events {types} (RUN_STARTED first and RUN_FINISHED last expected)")
    if "STATE_SNAPSHOT" not in types:
        out.append("POST /api/agui: no STATE_SNAPSHOT (the answer blocks)")
    steps = [t for t, e in events if e == "STEP_STARTED"]
    end = events[-1][0]
    first_step = steps[0] if steps else None
    timing = (f"first event {events[0][0]:.2f} s, first STEP_STARTED "
              f"{'-' if first_step is None else f'{first_step:.2f} s'}, last event {end:.2f} s, "
              f"{len(events)} events, {sum(1 for _, e in seen if e == ':keepalive')} keep-alives")
    if first_step is None:
        out.append("POST /api/agui: no STEP_STARTED event")
    elif end - first_step < STREAM_GAP_S:
        out.append(f"POST /api/agui: the first step arrived {end - first_step:.3f} s before the end; "
                   "the reply looks buffered, not streamed")
    return out, timing


INVESTIGATE_Q = "Why did total sales fall in December 2013?"   # the first "Investigate" chip


def investigate_switch(health: dict) -> bool | None:
    """What ``/api/health`` says about investigations: True (on), False (off), None (it does not
    say). Read from ``investigate.enabled`` (or a plain ``investigate`` boolean)."""
    v = health.get("investigate")
    if isinstance(v, dict):
        v = v.get("enabled")
    return v if isinstance(v, bool) else None


def investigation_problems(status: int, ctype: str, events: list[dict],
                           switch: bool | None) -> tuple[str, list[str]]:
    """The live investigation stream. Returns (verdict "ok" | "off" | "FAIL", problems)."""
    if status != 200 or "text/event-stream" not in ctype:
        return "FAIL", [f"POST /api/agui (investigation): HTTP {status} {ctype}"]
    types = [str(e.get("type")) for e in events]
    snaps = [e.get("snapshot") or {} for e in events if e.get("type") == "STATE_SNAPSHOT"]
    final = snaps[-1] if snaps else {}
    route = next((b.get("route") for b in final.get("blocks") or []
                  if isinstance(b, dict) and b.get("type") == "working"), None)
    if switch is None and "SUBAGENT_STARTED" not in types and route != "investigate":
        return "off", [f"health does not say, and the answer came by route {route!r} "
                       f"(status {final.get('status')!r}): investigations look switched off"]
    out = []
    if switch is True and route != "investigate":
        out.append(f"/api/health says investigations are on, but the answer came by route "
                   f"{route!r} (status {final.get('status')!r}), not 'investigate'")
    out += event_order_problems(types, events)
    out += final_answer_problems(snaps, final)
    return ("FAIL" if out else "ok"), out


def event_order_problems(types: list[str], events: list[dict]) -> list[str]:
    """RUN_STARTED first and RUN_FINISHED last, no RUN_ERROR, and every sub-agent ended."""
    out = []
    if not types or types[0] != "RUN_STARTED" or types[-1] != "RUN_FINISHED":
        out.append(f"events start {types[:1]} and end {types[-1:]} "
                   "(RUN_STARTED first and RUN_FINISHED last expected)")
    if "RUN_ERROR" in types:
        err = next(e for e in events if e.get("type") == "RUN_ERROR")
        out.append(f"RUN_ERROR {err.get('code')}: {err.get('message')}")
    if "SUBAGENT_STARTED" not in types:
        out.append("no SUBAGENT_STARTED event: the tasks were not streamed as sub-agents")
    elif types.count("SUBAGENT_STARTED") != types.count("SUBAGENT_FINISHED") + types.count("SUBAGENT_ERROR"):
        out.append("a sub-agent started and never finished or failed")
    return out


def final_answer_problems(snaps: list[dict], final: dict) -> list[str]:
    """A working snapshot with the plan, then a final answer with a plan, two findings and no
    failed task."""
    out = []
    working = [s for s in snaps[:-1] if s.get("status") == "working"]
    if not any((s.get("blocks") or [{}])[0].get("type") == "plan" for s in working):
        out.append(f"no working snapshot with a plan ({len(working)} working snapshots)")
    if final.get("status") != "answered":
        out.append(f"final snapshot status {final.get('status')!r}, expected 'answered'")
    kinds = [str(b.get("type")) for b in final.get("blocks") or [] if isinstance(b, dict)]
    if "plan" not in kinds:
        out.append(f"final snapshot has no plan block (blocks {kinds})")
    if kinds.count("finding") < 2:
        out.append(f"final snapshot has {kinds.count('finding')} findings, expected at least 2")
    out += failed_task_problems(final)
    return out


def failed_task_problems(final: dict) -> list[str]:
    """Every task of the final plan that ended ``failed``, one line each. The answer can still
    say "answered" with a failed agent (the writer uses what the others found), so the status
    alone does not prove every agent ran."""
    out = []
    for b in final.get("blocks") or []:
        if not isinstance(b, dict) or b.get("type") != "plan":
            continue
        for t in b.get("tasks") or []:
            if isinstance(t, dict) and t.get("status") == "failed":
                note = f": {t.get('note')}" if t.get("note") else ""
                out.append(f"task {t.get('id')} ({t.get('label') or t.get('agent')}) failed{note}")
    return out


def site_main(base: str, csp_file: Path, summary: Path | None, stream: bool = True,
              health: dict | None = None) -> bool:
    """The --site checks. True when something failed."""
    csp = load_csp(csp_file)
    failed = False
    for label, probs in [("page and headers", page_problems(base, csp)),
                         ("old addresses", old_route_problems(base, stream))]:
        print(f"\n[{'ok' if not probs else 'FAIL'}] {label}")
        for p in probs:
            print(f"  problem: {p}")
        failed |= bool(probs)
    if not stream:
        print("\n[skip] AG-UI stream: --no-stream (no streaming function in this stack yet)")
        return failed
    status, ctype, seen, total = read_agui(base, "What were sales in 2013?")
    probs, timing = stream_problems(status, ctype, seen)
    print(f"\n[{'ok' if not probs else 'FAIL'}] AG-UI stream: {timing or '-'} (request took {total:.2f} s)")
    for p in probs:
        print(f"  problem: {p}")
    failed |= bool(probs)
    if summary:
        with summary.open("a", encoding="utf-8") as f:
            f.write(f"AG-UI stream on {base}: {timing or 'no events'}; "
                    f"{'streamed' if not probs else 'FAILED: ' + '; '.join(probs)}\n\n")
    failed |= investigation_main(base, summary, investigate_switch(health or {}))
    return failed


def investigation_main(base: str, summary: Path | None, switch: bool | None) -> bool:
    """The investigation check (ADR-0035). True when it failed; "off" is not a failure."""
    if switch is False:
        verdict, probs, line = "off", ["health reports investigations switched off"], ""
    else:
        events: list[dict] = []
        status, ctype, seen, total = read_agui(base, INVESTIGATE_Q, props={"progress": "1"},
                                               events=events)
        verdict, probs = investigation_problems(status, ctype, events, switch)
        types = [str(e.get("type")) for e in events]
        line = (f"{types.count('SUBAGENT_STARTED')} sub-agents, "
                f"{types.count('STATE_SNAPSHOT')} snapshots, {total:.1f} s")
    print(f"\n[{verdict}] investigation: {INVESTIGATE_Q} {line}")
    for p in probs:
        print(f"  {'problem' if verdict == 'FAIL' else 'note'}: {p}")
    if summary:
        with summary.open("a", encoding="utf-8") as f:
            f.write(f"Investigation on {base}: {verdict}{'; ' + line if line else ''}"
                    f"{'; ' + '; '.join(probs) if probs else ''}\n\n")
    return verdict == "FAIL"


# --- the demand-planning agent (ADR-0036) ----------------------------------------------------------

DEMAND_SKILL = "review-forecast"
DEMAND_CARD_PATH = "/.well-known/agent-card.json"
DEMAND_NO_TOKEN_CALL = {"jsonrpc": "2.0", "id": 1, "method": "GetTask", "params": {"id": "does-not-exist"}}
DEMAND_REVIEWS_PATH = "/api/reviews?series_id=total&period=2013-06"


def _json(body: bytes) -> object:
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None


def card_problems(status: int, body: bytes) -> list[str]:
    """The public agent card: 200, JSON, and a skill with id ``review-forecast``."""
    card = _json(body)
    if status != 200 or not isinstance(card, dict):
        return [f"GET {DEMAND_CARD_PATH}: HTTP {status}, {'JSON' if card is not None else 'not JSON'} "
                f"({body[:80]!r})"]
    ids = [s.get("id") for s in card.get("skills") or [] if isinstance(s, dict)]
    if DEMAND_SKILL not in ids:
        return [f"agent card names skills {ids}, not {DEMAND_SKILL!r}"]
    return []


def no_token_problems(status: int, body: bytes) -> list[str]:
    """A task call without a token must be refused with 401, before anything is read."""
    if status != 401:
        return [f"task call without a token: HTTP {status}, expected 401 ({body[:80]!r})"]
    return []


def reviews_problems(status: int, body: bytes) -> list[str]:
    """The sales assistant's public review route: 200 JSON with ``"available": true``."""
    data = _json(body)
    if status != 200 or not isinstance(data, dict):
        return [f"GET {DEMAND_REVIEWS_PATH}: HTTP {status}, {'JSON' if data is not None else 'not JSON'} "
                f"({body[:80]!r})"]
    if data.get("available") is not True:
        return [f"GET {DEMAND_REVIEWS_PATH}: available is {data.get('available')!r}, expected true"]
    return []


def demand_main(agent_url: str, base: str, summary: Path | None) -> bool:
    """The --demand checks. True when something failed. No credentials, no model call."""
    agent = agent_url.rstrip("/")
    checks: list[tuple[str, list[str]]] = []
    c, _, b = fetch(agent + DEMAND_CARD_PATH)
    checks.append(("agent card", card_problems(c, b)))
    c, _, b = fetch(agent + "/", "POST", DEMAND_NO_TOKEN_CALL, headers={"A2A-Version": "1.0"})
    checks.append(("task call without a token", no_token_problems(c, b)))
    c, _, b = fetch(base + DEMAND_REVIEWS_PATH)
    checks.append(("reviews through the sales assistant", reviews_problems(c, b)))
    failed = False
    for label, probs in checks:
        print(f"\n[{'ok' if not probs else 'FAIL'}] demand agent: {label}")
        for p in probs:
            print(f"  problem: {p}")
        failed |= bool(probs)
    if summary:
        with summary.open("a", encoding="utf-8") as f:
            f.write(f"Demand agent {agent}: " + "; ".join(
                f"{label} {'ok' if not probs else 'FAILED: ' + ', '.join(probs)}" for label, probs in checks)
                + "\n\n")
    return failed


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("base_url", help="the site_url output, e.g. https://dxxxx.cloudfront.net")
    ap.add_argument("--no-forecast", action="store_true", help="skip the forecast question")
    ap.add_argument("--expect-service", action="store_true",
                    help="fail unless the FastAPI service image answers (x-request-id header)")
    ap.add_argument("--site", action="store_true",
                    help="also check the React page, its headers, the old addresses and the "
                         "AG-UI stream (ADR-0031)")
    ap.add_argument("--no-stream", action="store_true",
                    help="with --site: skip the AG-UI checks (a stack without the streaming function)")
    ap.add_argument("--csp-file", type=Path, default=ROOT / "web" / "csp.json",
                    help="the policy the page must carry (default web/csp.json)")
    ap.add_argument("--summary", type=Path, default=None,
                    help="append the stream timing here ($GITHUB_STEP_SUMMARY)")
    ap.add_argument("--demand", metavar="AGENT_URL", default=None,
                    help="also check the demand-planning agent (ADR-0036): its public card, a 401 "
                         "without a token, and /api/reviews on the site (output demand_agent_url)")
    args = ap.parse_args(argv)
    base = args.base_url.rstrip("/")
    code, h = call(base + "/api/health")
    print(f"health: HTTP {code}, enabled {h.get('enabled')}, model {h.get('model')}, "
          f"today {h.get('today')}, forecast store {h.get('forecast_store')}, "
          f"knowledge graph {h.get('knowledge_graph')}, investigate {h.get('investigate', 'not reported')}, "
          f"observability {h.get('observability', 'not reported')}")
    failed = code != 200 or not h.get("enabled")
    service = served_by_service(base + "/api/health")
    print(f"served by: {'the agent service image (FastAPI)' if service else 'the zip chat function'}")
    if args.expect_service and not service:
        print("  problem: expected the agent service image (no x-request-id header)")
        failed = True
    total = 0.0
    for label, q, route in QUESTIONS:
        if route == "forecast" and args.no_forecast:
            continue
        if route == "graph" and not h.get("knowledge_graph"):
            print(f"\n[skip] {label}: health reports no knowledge graph")
            continue
        t0 = time.perf_counter()
        code, a = call(base + "/api/ask", {"question": q})
        secs = time.perf_counter() - t0
        bad = [f"HTTP {code}: {a.get('message') or a.get('error')}"] if code != 200 else problems(a, route)
        cost = float(a.get("cost_usd") or 0)
        total += cost
        print(f"\n[{'ok' if not bad else 'FAIL'}] {label}: {q}")
        print(f"  {str(a.get('text'))[:300]}")
        print(f"  route {a.get('route')}, model {a.get('model')}, cost ${cost:.6f}, {secs:.1f} s")
        for p in bad:
            print(f"  problem: {p}")
        failed |= bool(bad)
    if args.site:
        failed |= site_main(base, args.csp_file, args.summary, stream=not args.no_stream, health=h)
    if args.demand:
        failed |= demand_main(args.demand, base, args.summary)
    print(f"\n{'FAILED' if failed else 'all checks passed'}; model cost of these answers ${total:.6f}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
