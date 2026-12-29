"""The public Operations view (ADR-0037): the last 24 hours of answers, from our own table.

An answer is a chat's reply, or one step of a control tower case in which an agent worked
(``workflows/tower/numbers.py``).

Every answer writes three items, kept 7 days. Two have the same key: a small row (kind ``ops``: when,
route, status, seconds, model cost, error or not, release, its model calls by agent and prompt) and its
trace view (kind ``ops_trace``, ``trace_view.py``: names and numbers only). The third (kind ``ops_origin``,
key = the trace id) says which agent, prompt, model and release made the answer: a thumb and a correction
name an answer by its trace id. The summary reads the rows alone.
``GET /api/ops`` sums the last 24 hours; ``GET /api/ops/trace/{key}`` returns one answer's
trace. Nothing is read from CloudWatch, so a visitor cannot run up query costs and the service
needs no new permission. The summary is cached for ``CACHE_SECONDS`` per process.

**Eight partitions, not one.** DynamoDB takes at most 1,000 writes a second under one owner, and
every answer of every user writes here. So the items are spread over ``org`` and ``org.1`` to
``org.7``; the key itself says which one, so a trace is still one read. The summary reads all eight.

Never in an item: the question, the answer, a user id, a thread id, an error's message.
"""

from __future__ import annotations

import math
import re
import threading
import time
import zlib
from datetime import UTC, datetime
from typing import Any

from agentic_reporting.core.feedback_record import as_name
from agentic_reporting.core.release_record import current_release
from agentic_reporting.core.store.base import ORG, PutOptions, shard_owner

KIND, TRACE_KIND, ORIGIN_KIND = "ops", "ops_trace", "ops_origin"
ROUTE_OF_STEP = {"investigate": "case_investigate", "review": "case_review", "propose": "case_propose"}
AGENT_OF_ROUTE = {"investigate": "investigation", "case_investigate": "investigation",
                  "case_review": "demand_agent", "case_propose": "action"}
CHAT_AGENT = "sales_chat"        # answers every other route
SHARDS = 8                       # owners ``org``, ``org.1``, ... ``org.7``
KEEP_DAYS = 7
WINDOW_HOURS = 24
SCAN = 200                       # newest rows read from each partition (the store's maximum)
CACHE_SECONDS = 60.0
LIST = 10                        # rows in "slowest" and in "recent"
_KEY = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z-[0-9a-f]{6,32}$")

_cache: dict[int, tuple[float, dict[str, Any]]] = {}
_cache_lock = threading.Lock()


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(ts % 1 * 1000):03d}Z"


def _owner(key: str) -> str:
    """The partition of ``key``: the same key always gives the same one."""
    return shard_owner(zlib.crc32(key.encode()) % SHARDS)


def record(store: Any, seen: dict[str, Any], *, seconds: float, now: float | None = None) -> str | None:
    """Write one answer's item. ``seen`` is what ``metrics.answering`` yielded (route, status,
    cost_usd, error, trace, calls_by_prompt). Returns the key, or None when there is no store.
    Never raises."""
    if store is None:
        return None
    try:
        now = time.time() if now is None else now
        trace = seen.get("trace") or None
        tid = _trace_id(seen) or ""
        key = f"{_iso(now)}-{(tid or format(int(now * 1e6) & 0xFFFFFFFF, '08x'))[:32]}"
        body = {"at": _iso(now), "route": str(seen.get("route") or "unknown")[:32],
                "status": str(seen.get("status") or "unknown")[:32],
                "seconds": round(max(0.0, float(seconds)), 3),
                "cost_usd": round(float(seen.get("cost_usd") or 0.0), 7),
                "error": bool(seen.get("error")), "release": current_release(),
                "spans": len((trace or {}).get("spans") or []),
                "model_calls": int((trace or {}).get("model_calls") or 0),
                "calls_by_prompt": seen.get("calls_by_prompt") or []}
        keep_days = PutOptions(expires_at=int(now) + KEEP_DAYS * 86400)
        if trace:
            store.put(_owner(key), TRACE_KIND, key, trace, keep_days)
        if tid:
            store.put(_owner(tid), ORIGIN_KIND, tid, origin_of(seen), keep_days)
        store.put(_owner(key), KIND, key, body, keep_days)
        return key
    except Exception:  # noqa: BLE001 - the Operations view is never worth an answer
        return None


def agent_of(route: object) -> str:
    """The agent that answers questions of ``route``."""
    return AGENT_OF_ROUTE.get(str(route), CHAT_AGENT)


def origin_of(seen: dict[str, Any]) -> dict[str, Any]:
    """What made one answer: agent, trace id, release, and the prompt and model of that agent's last
    model call (the one that wrote the text), in the words of a feedback record."""
    agent = agent_of(seen.get("route"))
    origin: dict[str, Any] = {"agent": agent, "release": current_release(),
                              "trace_id": _trace_id(seen)}
    own = [call for call in seen.get("calls_by_prompt") or [] if call["agent"] == agent and call["prompt"]]
    if own:
        origin["prompt"] = {"name": own[-1]["prompt"], "hash": own[-1]["hash"]}
        origin["model"] = as_name(own[-1]["model"])
    return origin


def _trace_id(seen: dict[str, Any]) -> str | None:
    return (seen.get("trace") or {}).get("trace_id") or seen.get("trace_id") or None


def origin(store: Any, trace_id: str) -> dict[str, Any] | None:
    """``origin_of`` the answer with this trace id; None when unknown or no longer kept."""
    return store.get(_owner(trace_id), ORIGIN_KIND, trace_id)


def _pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    return round(s[min(len(s) - 1, max(0, math.ceil(p * len(s)) - 1))], 2)


def _row(key: str, b: dict[str, Any]) -> dict[str, Any]:
    return {"key": key, "at": b.get("at"), "route": b.get("route"), "status": b.get("status"),
            "seconds": b.get("seconds") or 0, "cost_usd": b.get("cost_usd") or 0,
            "error": bool(b.get("error")), "release": b.get("release"), "spans": b.get("spans") or 0,
            "model_calls": b.get("model_calls") or 0,
            "calls_by_prompt": b.get("calls_by_prompt") or []}


def _newest(store: Any) -> list[tuple[str, dict[str, Any]]]:
    """The newest rows of every partition, newest first."""
    items = [item for n in range(SHARDS)
             for item in store.query(shard_owner(n), KIND, newest_first=True, limit=SCAN)]
    return sorted(items, key=lambda item: item[0], reverse=True)


def _in_window(store: Any, now: float) -> list[dict[str, Any]]:
    """The rows of the last ``WINDOW_HOURS``, newest first."""
    since = _iso(now - WINDOW_HOURS * 3600)
    return [_row(k, b) for k, b in _newest(store) if isinstance(b, dict) and str(b.get("at") or "") >= since]


def numbers_by_agent(store: Any, *, now: float | None = None) -> dict[str, dict[str, Any]]:
    """The last ``WINDOW_HOURS`` of each agent that writes rows, for the Agents page. An agent that is not
    here writes none: nobody measures it. Empty without a store."""
    if store is None:
        return {}
    rows = _in_window(store, time.time() if now is None else now)
    return {agent: _numbers([row for row in rows if agent_of(row["route"]) == agent])
            for agent in (CHAT_AGENT, *AGENT_OF_ROUTE.values())}


def _numbers(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {"runs": len(rows), "errors": sum(row["error"] for row in rows),
            "p50_seconds": _pct([row["seconds"] for row in rows], 0.5),
            "cost_usd": round(sum(row["cost_usd"] for row in rows), 6)}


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
        rows = _in_window(store, now)
    except Exception as e:  # noqa: BLE001
        out["reason"] = f"The store could not be read ({type(e).__name__})."
        return out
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


def _read(store: Any, kind: str, key: str) -> Any:
    """The item from its partition; rows from before the split are all under ``org``."""
    return store.get(_owner(key), kind, key) or store.get(ORG, kind, key)


def trace(store: Any, key: str) -> dict[str, Any] | None:
    """One answer's item with its trace, for ``GET /api/ops/trace/{key}``; None when unknown or
    the key is not one of ours."""
    if store is None or not isinstance(key, str) or not _KEY.match(key):
        return None
    try:
        b, tr = _read(store, KIND, key), _read(store, TRACE_KIND, key)
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(b, dict) or not isinstance(tr, dict):
        return None
    return {**_row(key, b), "trace": {**tr, "type": "trace"}}    # a Trace block, as on the answer
