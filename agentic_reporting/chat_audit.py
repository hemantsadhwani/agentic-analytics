"""The chat's audit log: one line per answer, each holding the hash of the line before it.

A changed or removed line breaks the chain, so the log shows it. ``chat.ask`` writes a line for
every answer; ``session`` adds who asked and where.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from agentic_reporting.chat import ChatAnswer


def _audit_compare(c: dict[str, Any] | None) -> dict[str, Any] | None:
    """A comparison in the audit line: its rule, the second range and the second SQL's hash."""
    if not c:
        return None
    return {"relation": c["relation"], "second_range": [c["second_range"]["start"],
                                                        c["second_range"]["end"]],
            "second_sql_sha256": hashlib.sha256(c["second_sql"].encode("utf-8")).hexdigest()}


class _Audit:
    """Append-only JSONL; each line carries the sha256 of the line before it."""

    def __init__(self, path: Path | None) -> None:
        self.path = path

    def write(self, answer: ChatAnswer, extra: dict[str, Any] | None = None) -> None:
        """``extra``: who asked and where (user, thread, turn, raw message), from ``session``."""
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        prev = "0" * 64
        if self.path.exists():
            lines = self.path.read_text(encoding="utf-8").splitlines()
            if lines:
                prev = hashlib.sha256(lines[-1].encode("utf-8")).hexdigest()
        rec = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "prev": prev,
               "route": answer.route, "citations": [c["id"] for c in answer.citations],
               "question": answer.question, "status": answer.status, "sql": answer.sql,
               "metric": (answer.metric or {}).get("name"), "model": answer.model,
               "check_ok": (answer.check or {}).get("ok"), "answer_mode": answer.answer_mode,
               "rows": len(answer.rows), "cost_usd": round(answer.cost_usd, 6),
               "compare": _audit_compare(answer.compare)}
        if answer.cypher:
            rec["cypher"] = answer.cypher
        if answer.versions:                     # which ontology, which learned names (ADR-0046)
            rec["versions"] = answer.versions
        if answer.learned:
            rec["learned"] = {used["typed"]: used["target"] for used in answer.learned}
        if answer.reader:                       # the model's reading, kept with the answer
            rec["reader"] = {k: answer.reader.get(k) for k in (
                "model", "outcome", "request", "problems", "error", "latency_ms")}
        if answer.tool:
            rec["tool"] = {k: answer.tool[k] for k in ("name", "arguments", "repaired")}
            if answer.tool.get("dropped"):      # the model's guesses, never sent (ADR-0018)
                rec["tool"]["dropped"] = answer.tool["dropped"]
            rec["forecast_run"] = (answer.forecast_meta or {}).get("run_id")
        rec.update(extra or {})
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
