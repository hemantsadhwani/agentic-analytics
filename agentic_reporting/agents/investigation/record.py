"""The run record: one item per investigation in the state store, and one trace id on every
log line of the run (the investigation id).

    record.log(run.id, "plan", source="planner", tasks=4)
    record.save(store, run, written, wire, results)     # never raises

The item (owner ``org`` for the public page, ``u:<id>`` signed in; kind ``investigation``; key
the investigation id; kept 90 days) holds: the question, the scope and periods, the plan and
its source (with the planner's attempts and problems), each task (agent, ask, round, status,
ms, steps, the tools, SQL and row counts it used), each finding's check verdict, the summary's
check, model calls, tokens, cost, time and the final status. A write that fails is logged and
the answer goes out anyway.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from typing import Any

from agentic_reporting.core import jsonlines
from agentic_reporting.core.store.base import PutOptions

KIND = "investigation"
TTL_DAYS = 90
MAX_BYTES = 350_000            # under DynamoDB's 400 KB item limit


def log(trace: str, event: str, **fields: Any) -> None:
    """One JSON line, tagged with the investigation id."""
    jsonlines.emit({"at": datetime.now(UTC).isoformat(timespec="seconds"), "trace": trace,
                    "event": f"investigate_{event}", **fields})


def new_id(now: float | None = None) -> str:
    import uuid
    t = datetime.fromtimestamp(now if now is not None else time.time(), UTC)
    return f"inv-{t.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"


def body(run: Any, written: Any, wire: Any, results: list[Any]) -> dict[str, Any]:
    by_task = {r.task_id: r for r in results}
    meter = run.meter.to_dict()
    tasks = []
    for t in run.board.tasks.values():
        r = by_task.get(t.id)
        tasks.append({"id": t.id, "agent": t.agent, "ask": t.ask, "round": t.round,
                      "status": t.status, "ms": t.ms, "steps": list(t.steps), "note": t.note,
                      "within": t.within.model_dump() if t.within else None, "mover": t.mover,
                      "used": (r.record if r else {}),
                      "picks": run.record.get("tasks", {}).get(t.id, {}).get("picks", [])})
    out = {
        "id": run.id, "question": run.question, "status": wire.status,
        "scope": run.scope.model_dump(), "periods": run.periods.model_dump(),
        "understood": run.understood, "data_notes": wire.data_notes,
        "plan_source": wire.plan_source, "planner": run.record.get("planner"),
        "follow_up": run.record.get("follow_up"), "notes": run.notes, "tasks": tasks,
        "findings": [{"task_id": f.task_id, "agent": f.agent, "title": f.title,
                      "status": f.status, "checked": f.checked, "note": f.note,
                      "sources": [s.id for s in f.sources]} for f in wire.findings],
        "unfinished": wire.unfinished, "answer_mode": written.answer_mode if written else None,
        "text": written.text if written else None,
        "summary_check": written.check if written else None,
        "writer": written.record if written else None,
        "model_calls": meter["model_calls"], "input_tokens": meter["input_tokens"],
        "output_tokens": meter["output_tokens"], "cost_usd": meter["cost_usd"],
        "ms": meter["ms"], "calls": meter["calls"],
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    return _fit(json.loads(json.dumps(out, default=str)))


def _fit(b: dict[str, Any]) -> dict[str, Any]:
    """Drop the bulkiest detail until the item fits (attempts, then SQL)."""
    def size() -> int:
        return len(json.dumps(b, ensure_ascii=False).encode("utf-8"))
    if size() > MAX_BYTES:
        for k in ("planner", "follow_up", "writer"):
            if isinstance(b.get(k), dict):
                b[k].pop("attempts", None)
        for t in b["tasks"]:
            t["picks"] = []
    if size() > MAX_BYTES:
        for t in b["tasks"]:
            t["used"] = {"trimmed": True}
        b["truncated"] = True
    return b


def save(store: Any, run: Any, written: Any, wire: Any, results: list[Any]) -> bool:
    """Write the record. Never raises: a failed write is logged and the answer stands."""
    if store is None:
        log(run.id, "record_skipped", reason="no state store")
        return False
    try:
        item = body(run, written, wire, results)
        store.put(run.owner, KIND, run.id, item,
                  PutOptions(expires_at=int(time.time()) + TTL_DAYS * 86400))
        log(run.id, "recorded", owner=run.owner, bytes=len(json.dumps(item)))
        return True
    except Exception as e:  # noqa: BLE001  the record must never break the answer
        log(run.id, "record_failed", error=f"{type(e).__name__}: {str(e)[:200]}")
        return False
