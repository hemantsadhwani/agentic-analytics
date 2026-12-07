"""Smoke test of a deployed stack: three or four questions through the real API, checked.

    python infra/smoke.py https://dxxxxxxxx.cloudfront.net
    python infra/smoke.py https://dxxxxxxxx.cloudfront.net --no-forecast   # before a store exists

Runs only when given a URL; it costs three to eight model calls (well under $0.01). The graph
question (ADR-0030) is asked only when ``/api/health`` reports a knowledge graph.
Standard library only. Exit code 0 = every check passed, 1 = something failed (it says what).

Checks, per question: HTTP 200, status "answered", the expected route, and numbers present
(rows, or digits in the text). The forecast answer must also carry p10/p50/p90 columns and
its provenance (the run that made it). The cost per answer is printed from the response.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request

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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("base_url", help="the site_url output, e.g. https://dxxxx.cloudfront.net")
    ap.add_argument("--no-forecast", action="store_true", help="skip the forecast question")
    args = ap.parse_args(argv)
    base = args.base_url.rstrip("/")
    code, h = call(base + "/api/health")
    print(f"health: HTTP {code}, enabled {h.get('enabled')}, model {h.get('model')}, "
          f"today {h.get('today')}, forecast store {h.get('forecast_store')}, "
          f"knowledge graph {h.get('knowledge_graph')}")
    failed = code != 200 or not h.get("enabled")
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
    print(f"\n{'FAILED' if failed else 'all checks passed'}; model cost of these answers ${total:.6f}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
