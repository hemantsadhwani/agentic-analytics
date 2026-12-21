"""A small load test of a deployed stack: N requests, C at a time, one JSON summary.

    python infra/load_test.py https://<site> --path /api/health --requests 40 --concurrency 8
    python infra/load_test.py https://<site> --ask "Sales by month, 2013" --requests 12 --concurrency 6
    python infra/load_test.py https://<site> --out load.json   # also writes the summary

``<site>`` is the stack's site_url output (https://dxxxxxxxx.cloudfront.net).

Without ``--ask`` it sends GET ``--path`` (default ``/api/health``: no model call, $0). With
``--ask`` it POSTs ``{"question": ...}`` to ``/api/ask``: every request is a real question, so it
costs model calls and counts against the day's question cap (DAILY_CALL_CAP). Expect 429s: API
Gateway throttles the whole API (api_rate_limit, api_burst_limit) and the service limits each
visitor per minute; a 429 is the stack protecting itself, and it is counted, not hidden.

Prints one JSON object: the target, method, requests, concurrency, wall seconds, the count of
each HTTP status (a request that got no HTTP answer at all, such as a refused connection or a
timeout, counts under "error"), and the request time's p50, p95 and max in seconds (every
request, whatever its status; nearest-rank percentiles).

Guard rails: at most 200 requests and 20 at a time (more is refused, not trimmed); each request
gives up after ``--timeout`` seconds (default 35: API Gateway stops at 30); the target must be
https, except localhost or 127.0.0.1 (a local stub).

Standard library only (threads + urllib). Exit code 0 when the run completed, whatever the
statuses were: this measures, it does not judge. 2 = refused arguments, 1 = the summary could
not be written.
"""

from __future__ import annotations

import argparse
import http.client
import json
import math
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

MAX_REQUESTS = 200
MAX_CONCURRENCY = 20
LOCAL_HOSTS = {"localhost", "127.0.0.1"}
ASK_PATH = "/api/ask"
DEFAULT_PATH = "/api/health"


def target_problem(base_url: str) -> str | None:
    """Why this base URL is refused, or None. https anywhere; plain http only on this machine."""
    parts = urllib.parse.urlsplit(base_url)
    if not parts.hostname:
        return f"no host in {base_url!r}"
    if parts.scheme == "https":
        return None
    if parts.scheme == "http" and parts.hostname in LOCAL_HOSTS:
        return None
    return f"{base_url!r}: only https, or http on localhost / 127.0.0.1"


def one_request(url: str, body: bytes | None, timeout: float) -> tuple[str, float]:
    """(status, seconds). The status is the HTTP code as text, or "error" when no HTTP answer came."""
    req = urllib.request.Request(url, data=body, method="POST" if body is not None else "GET",
                                 headers={"content-type": "application/json",
                                          "user-agent": "aref-load-test"})
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read()
            status = str(r.status)
    except urllib.error.HTTPError as e:
        e.read()
        status = str(e.code)
    except (urllib.error.URLError, OSError, http.client.HTTPException):  # refused, reset, DNS, timeout, cut
        status = "error"
    return status, time.perf_counter() - start


def percentile(values: list[float], q: float) -> float:
    """Nearest-rank percentile (q in 0..100) of a non-empty list."""
    ordered = sorted(values)
    rank = max(1, math.ceil(q / 100 * len(ordered)))
    return ordered[rank - 1]


@dataclass(frozen=True)
class Load:
    """How hard to press: how many requests, how many at a time, and each one's timeout."""

    requests: int
    concurrency: int
    timeout: float


def run(base_url: str, path: str, question: str | None, load: Load) -> dict:
    url = base_url.rstrip("/") + path
    body = None if question is None else json.dumps({"question": question}).encode("utf-8")
    requests, concurrency = load.requests, load.concurrency
    start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        results = list(pool.map(lambda _: one_request(url, body, load.timeout), range(requests)))
    wall = time.perf_counter() - start
    counts: dict[str, int] = {}
    for status, _ in results:
        counts[status] = counts.get(status, 0) + 1
    seconds = [s for _, s in results]
    return {
        "target": url,
        "method": "POST" if body is not None else "GET",
        "requests": requests,
        "concurrency": concurrency,
        "wall_seconds": round(wall, 3),
        "status_counts": dict(sorted(counts.items())),
        "seconds": {"p50": round(percentile(seconds, 50), 3), "p95": round(percentile(seconds, 95), 3),
                    "max": round(max(seconds), 3)},
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("base_url", help="the site_url output, e.g. https://dxxxx.cloudfront.net")
    what = ap.add_mutually_exclusive_group()
    what.add_argument("--path", default=None, help=f"GET this path (default {DEFAULT_PATH})")
    what.add_argument("--ask", metavar="QUESTION", default=None,
                      help=f"POST this question to {ASK_PATH} (real model calls)")
    ap.add_argument("--requests", type=int, default=20, help=f"how many requests (1-{MAX_REQUESTS})")
    ap.add_argument("--concurrency", type=int, default=4, help=f"how many at a time (1-{MAX_CONCURRENCY})")
    ap.add_argument("--timeout", type=float, default=35.0,
                    help="seconds per request before it counts as an error")
    ap.add_argument("--out", type=Path, default=None, help="also write the summary to this file")
    args = ap.parse_args(argv)

    if problem := target_problem(args.base_url):
        ap.error(problem)
    if not 1 <= args.requests <= MAX_REQUESTS:
        ap.error(f"--requests must be 1 to {MAX_REQUESTS}, not {args.requests}")
    if not 1 <= args.concurrency <= MAX_CONCURRENCY:
        ap.error(f"--concurrency must be 1 to {MAX_CONCURRENCY}, not {args.concurrency}")
    if not args.timeout > 0:
        ap.error("--timeout must be more than 0 seconds")
    path = ASK_PATH if args.ask is not None else (args.path or DEFAULT_PATH)
    if not path.startswith("/"):
        ap.error(f"--path must start with '/', not {path!r}")

    summary = run(args.base_url, path, args.ask, Load(args.requests, args.concurrency, args.timeout))
    text = json.dumps(summary, indent=2)
    print(text)
    if args.out is not None:
        try:
            args.out.write_text(text + "\n", encoding="utf-8")
        except OSError as e:
            print(f"could not write {args.out}: {e}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
