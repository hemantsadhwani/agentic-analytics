"""What a step's span shows in the trace: counts and ids, never the facts or the whole state."""

from __future__ import annotations

from typing import Any


# What a node's span shows: counts and ids, never the facts or the whole state.
def _query_summary(out: dict[str, Any]) -> dict[str, Any]:
    return {sid: {"rows": len(q.get("rows") or []), "facts": len(q.get("facts") or [])}
            for sid, q in (out.get("queries") or {}).items()}


def _fetch_summary(out: dict[str, Any]) -> dict[str, Any]:
    failures = out.get("fetch_failures") or {}
    fetched = sorted(set(out.get("forecast_meta") or {}) | set(failures))
    return {sid: {"rows": len(out["queries"][sid]["rows"]), "failure": failures.get(sid)}
            for sid in fetched}


def _draft_summary(out: dict[str, Any]) -> dict[str, Any]:
    return {"cursor": out.get("cursor"), "draft_failures": out.get("draft_failures") or {},
            "llm_calls": (out.get("budget") or {}).get("llm_calls"),
            "spent_usd": (out.get("budget") or {}).get("spent_usd")}


def _check_summary(out: dict[str, Any]) -> dict[str, Any]:
    return {sid: {"ok": c.get("ok"), "numbers_checked": c.get("numbers_checked"),
                  "unsupported": c.get("unsupported")}
            for sid, c in (out.get("checks") or {}).items()}
