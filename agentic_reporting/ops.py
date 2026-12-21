"""The public Operations view (ADR-0037): the last 24 hours of answers, from our own table.

Every answer writes two items (owner ``org``, kept 7 days, the same key): a small row (kind
``ops``: when, route, status, seconds, model cost, error or not) and its trace view (kind
``ops_trace``, ``trace_view.py``: names and numbers only). The summary reads the rows alone.
``GET /api/ops`` sums the last 24 hours; ``GET /api/ops/trace/{key}`` returns one answer's
trace. Nothing is read from CloudWatch, so a visitor cannot run up query costs and the service
needs no new permission. The summary is cached for ``CACHE_SECONDS`` per process.

Never in an item: the question, the answer, a user id, a thread id, an error's message.
"""

from __future__ import annotations

import math
import re
import threading
import time
from datetime import UTC, datetime
from typing import Any

from agentic_reporting.store.base import PutOptions

OWNER, KIND, TRACE_KIND = "org", "ops", "ops_trace"
KEEP_DAYS = 7
WINDOW_HOURS = 24
SCAN = 200                       # newest rows read for the summary (the store's maximum)
CACHE_SECONDS = 60.0
LIST = 10                        # rows in "slowest" and in "recent"
_KEY = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z-[0-9a-f]{6,32}$")

_cache: dict[int, tuple[float, dict[str, Any]]] = {}
_cache_lock = threading.Lock()


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(ts % 1 * 1000):03d}Z"


def record(store: Any, seen: dict[str, Any], *, seconds: float, now: float | None = None) -> str | None:
    """Write one answer's item. ``seen`` is what ``metrics.answering`` yielded (route, status,
    cost_usd, error, trace). Returns the key, or None when there is no store. Never raises."""
    if store is None:
        return None
    try:
        now = time.time() if now is None else now
        trace = seen.get("trace") or None
        tid = (trace or {}).get("trace_id") or seen.get("trace_id") or ""
        key = f"{_iso(now)}-{(tid or format(int(now * 1e6) & 0xFFFFFFFF, '08x'))[:32]}"
        body = {"at": _iso(now), "route": str(seen.get("route") or "unknown")[:32],
                "status": str(seen.get("status") or "unknown")[:32],
                "seconds": round(max(0.0, float(seconds)), 3),
                "cost_usd": round(float(seen.get("cost_usd") or 0.0), 7),
                "error": bool(seen.get("error")),
                "spans": len((trace or {}).get("spans") or []),
                "model_calls": int((trace or {}).get("model_calls") or 0)}
        keep_days = PutOptions(expires_at=int(now) + KEEP_DAYS * 86400)
        if trace:
            store.put(OWNER, TRACE_KIND, key, trace, keep_days)
        store.put(OWNER, KIND, key, body, keep_days)
        return key
    except Exception:  # noqa: BLE001 - the Operations view is never worth an answer
        return None


def _pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    return round(s[min(len(s) - 1, max(0, math.ceil(p * len(s)) - 1))], 2)


def _row(key: str, b: dict[str, Any]) -> dict[str, Any]:
    return {"key": key, "at": b.get("at"), "route": b.get("route"), "status": b.get("status"),
            "seconds": b.get("seconds") or 0, "cost_usd": b.get("cost_usd") or 0,
            "error": bool(b.get("error")), "spans": b.get("spans") or 0,
            "model_calls": b.get("model_calls") or 0}


def summary(store: Any, *, now: float | None = None, cache: bool = True) -> dict[str, Any]:
    """The last ``WINDOW_HOURS`` of answers, for ``GET /api/ops``. Never raises: an unreadable
    store gives ``available: false`` and a reason."""
    now = time.time() if now is None else now
    if cache:
        with _cache_lock:
            hit = _cache.get(id(store))
        if hit is not None and now - hit[0] < CACHE_SECONDS:
            return hit[1]
    out: dict[str, Any] = {"available": False, "window_hours": WINDOW_HOURS,
                           "updated_at": _iso(now)}
    if store is None:
        out["reason"] = "No state store here."
        return out
    try:
        items = store.query(OWNER, KIND, newest_first=True, limit=SCAN)
    except Exception as e:  # noqa: BLE001
        out["reason"] = f"The store could not be read ({type(e).__name__})."
        return out
    since = _iso(now - WINDOW_HOURS * 3600)
    rows = [_row(k, b) for k, b in items if isinstance(b, dict) and str(b.get("at") or "") >= since]
    secs = [r["seconds"] for r in rows]
    routes: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        routes.setdefault(str(r["route"]), []).append(r)
    out.update(available=True,
               totals={"answers": len(rows), "errors": sum(1 for r in rows if r["error"]),
                       "p50_s": _pct(secs, 0.5), "p95_s": _pct(secs, 0.95),
                       "cost_usd": round(sum(r["cost_usd"] for r in rows), 6),
                       "model_calls": sum(r["model_calls"] for r in rows)},
               by_route=sorted(({"route": k, "answers": len(v),
                                 "p50_s": _pct([r["seconds"] for r in v], 0.5),
                                 "cost_usd": round(sum(r["cost_usd"] for r in v), 6)}
                                for k, v in routes.items()), key=lambda x: -x["answers"]),
               slowest=sorted(rows, key=lambda r: -r["seconds"])[:LIST],
               recent=rows[:LIST])
    if cache:
        with _cache_lock:
            _cache[id(store)] = (now, out)
    return out


def trace(store: Any, key: str) -> dict[str, Any] | None:
    """One answer's item with its trace, for ``GET /api/ops/trace/{key}``; None when unknown or
    the key is not one of ours."""
    if store is None or not isinstance(key, str) or not _KEY.match(key):
        return None
    try:
        b, tr = store.get(OWNER, KIND, key), store.get(OWNER, TRACE_KIND, key)
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(b, dict) or not isinstance(tr, dict):
        return None
    return {**_row(key, b), "trace": {**tr, "type": "trace"}}    # a Trace block, as on the answer
