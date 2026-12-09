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
    (``/chat``, ``/reports/<id>``) and ``/?q=`` serve the same index.html (the path function),
    ``/privacy.html``, ``/config.json`` and ``/report-frame.html`` still answer, a hashed asset is
    cached for a year;
  * headers: the strict CSP on ``/`` (web/csp.json's directives; connect-src may add the sign-in
    origin), the viewer's own CSP on ``/report-frame.html``, and NO page CSP on ``/api/*``;
  * old addresses (ADR-0031's table): every signed-in route answers 401 without a token (a missing
    route would be 404), ``/api/ask/stream`` streams; ``/api/me/agui`` reaches the service (401);
  * the stream: ``POST /api/agui`` returns AG-UI events, RUN_STARTED first and RUN_FINISHED last,
    and at least one STEP_STARTED arrives well BEFORE the stream ends, so the steps were not
    held back and sent in one piece. Time to the first event, to the first step and the total
    are printed (and appended to ``--summary``, GitHub's job summary).
These add two model calls (the stream question and /api/ask/stream).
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


def page_problems(base: str, csp: dict) -> list[str]:
    out: list[str] = []
    code, h, root = fetch(base + "/")
    text = root.decode("utf-8", "replace")
    if code != 200 or "text/html" not in h.get("content-type", ""):
        return [f"/: HTTP {code} {h.get('content-type')}"]
    if 'id="root"' not in text or not re.search(r'<script[^>]+src="/assets/[^"]+\.js"', text):
        out.append("/: not the React app (no root element or no /assets/ script)")
    out += csp_problems(h.get("content-security-policy"), csp["app"], "/")
    for path in ["/chat", "/reports/smoke-none", "/?q=" + urllib.parse.quote("What were sales in 2013?")]:
        c, hh, b = fetch(base + path)
        if c != 200 or b != root:
            out.append(f"{path}: HTTP {c}, {'same' if b == root else 'not the same'} page as /")
    c, hh, b = fetch(base + "/privacy.html")
    if c != 200 or b"rivacy" not in b:
        out.append(f"/privacy.html: HTTP {c}")
    c, hh, b = fetch(base + "/config.json")
    try:
        ok = c == 200 and "env" in json.loads(b)
    except ValueError:
        ok = False
    if not ok:
        out.append(f"/config.json: HTTP {c}, not the sign-in settings")
    c, hh, b = fetch(base + csp["viewer_path"])
    if c != 200:
        out.append(f"{csp['viewer_path']}: HTTP {c}")
    out += csp_problems(hh.get("content-security-policy"), csp["viewer"], csp["viewer_path"])
    asset = re.search(r'src="(/assets/[^"]+\.js)"', text)
    if asset:
        c, hh, _ = fetch(base + asset.group(1))
        if c != 200 or "immutable" not in hh.get("cache-control", ""):
            out.append(f"{asset.group(1)}: HTTP {c}, cache-control {hh.get('cache-control')!r}")
    c, hh, _ = fetch(base + "/api/health")
    if "script-src" in hh.get("content-security-policy", ""):
        out.append("/api/health: carries the page's CSP; the API's headers must stay as they were")
    return out


def old_route_problems(base: str, stream: bool = True) -> list[str]:
    out = []
    for method, path in SIGNED_IN_ROUTES:
        c, _, b = fetch(base + path, method, body={} if method == "POST" else None)
        if c != 401:
            out.append(f"{method} {path}: HTTP {c} without a token, expected 401 ({b[:80]!r})")
    c, h, b = fetch(base + "/api/ask/stream", "POST", {"question": "What were sales in 2013?"})
    if c != 200 or "text/event-stream" not in h.get("content-type", "") or b"answer" not in b:
        out.append(f"POST /api/ask/stream: HTTP {c} {h.get('content-type')}")
    if not stream:
        return out
    c, h, _ = fetch(base + "/api/me/agui", "POST", agui_input("What were sales in 2013?"),
                    headers={"authorization": "Bearer not-a-token"})
    if c != 401 or not h.get("x-request-id"):
        out.append(f"POST /api/me/agui with a bad token: HTTP {c} (expected 401 from the service)")
    return out


def agui_input(question: str) -> dict:
    run = f"smoke-{int(time.time())}"
    return {"threadId": run, "runId": run, "state": {}, "tools": [], "context": [], "forwardedProps": {},
            "messages": [{"id": "u1", "role": "user", "content": question}]}


def read_agui(base: str, question: str,
              timeout: float = 120.0) -> tuple[int, str, list[tuple[float, str]], float]:
    """POST /api/agui and read the stream line by line as it arrives: (status, content type,
    [(seconds since the request, event type or ':keepalive')], total seconds)."""
    data = json.dumps(agui_input(question)).encode("utf-8")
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
                    seen.append((now, str(json.loads(line[5:]).get("type"))))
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


def site_main(base: str, csp_file: Path, summary: Path | None, stream: bool = True) -> bool:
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
    args = ap.parse_args(argv)
    base = args.base_url.rstrip("/")
    code, h = call(base + "/api/health")
    print(f"health: HTTP {code}, enabled {h.get('enabled')}, model {h.get('model')}, "
          f"today {h.get('today')}, forecast store {h.get('forecast_store')}, "
          f"knowledge graph {h.get('knowledge_graph')}")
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
        failed |= site_main(base, args.csp_file, args.summary, stream=not args.no_stream)
    print(f"\n{'FAILED' if failed else 'all checks passed'}; model cost of these answers ${total:.6f}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
