"""What a step's span shows in the trace: counts and ids, never the facts or the whole state."""

from __future__ import annotations

from typing import Any


def query_summary(out: dict[str, Any]) -> dict[str, Any]:
    """Per section: how many rows and facts its query gave."""
    return {sid: {"rows": len(q.get("rows") or []), "facts": len(q.get("facts") or [])}
            for sid, q in (out.get("queries") or {}).items()}


def fetch_summary(out: dict[str, Any]) -> dict[str, Any]:
    """Per forecast section: how many rows came back, or why none did."""
    failures = out.get("fetch_failures") or {}
    fetched = sorted(set(out.get("forecast_meta") or {}) | set(failures))
    return {sid: {"rows": len(out["queries"][sid]["rows"]), "failure": failures.get(sid)}
            for sid in fetched}


def draft_summary(out: dict[str, Any]) -> dict[str, Any]:
    """How far the drafting is, what failed, and what it has cost so far."""
    return {"cursor": out.get("cursor"), "draft_failures": out.get("draft_failures") or {},
            "llm_calls": (out.get("budget") or {}).get("llm_calls"),
            "spent_usd": (out.get("budget") or {}).get("spent_usd")}


def check_summary(out: dict[str, Any]) -> dict[str, Any]:
    """Per section: passed or not, how many numbers were checked, which had no source."""
    return {sid: {"ok": c.get("ok"), "numbers_checked": c.get("numbers_checked"),
                  "unsupported": c.get("unsupported")}
            for sid, c in (out.get("checks") or {}).items()}


def repair_summary(out: dict[str, Any]) -> dict[str, Any]:
    """Which sections were written again."""
    return {"repaired": out.get("repaired")}


def render_summary(out: dict[str, Any]) -> dict[str, Any]:
    """How many numbers were checked, and how many had no source."""
    return {"numbers_checked": out.get("numbers_checked"), "unverified": len(out.get("unverified") or [])}


def publish_summary(out: dict[str, Any]) -> dict[str, Any]:
    """Where the report was written."""
    return {"published_path": out.get("published_path")}
