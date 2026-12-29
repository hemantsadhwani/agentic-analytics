"""An answer as plain text for the command line."""

from __future__ import annotations

import json
from typing import Any

from agentic_reporting.agents.sales_chat.chat.answer import ChatAnswer


def _option_line(o: dict[str, Any]) -> str:
    """One option of a question back, with the flag or the rephrased question that picks it."""
    return (f"   option: {o['label']}"
            + (f"   (--metric {o['metric']})" if "metric" in o else "")
            + (f"   (ask: {o['rephrase']})" if "rephrase" in o else ""))


def _tool_lines(a: ChatAnswer) -> list[str]:
    """The forecast tool called (or not), and the arguments dropped before the check."""
    if not a.tool:
        return []
    lines = [f"   tool ({a.tool['path']}, {a.model}"
             f"{', repaired once' if a.tool['repaired'] else ''}): {a.tool['name']} "
             f"{json.dumps(a.tool['arguments'], sort_keys=True)}"
             f"{' over MCP' if a.forecast_meta else ' (not called)'}"]
    if a.tool.get("dropped"):
        lines.append(f"   dropped before the check (the question did not give them): "
                     f"{json.dumps(a.tool['dropped'], sort_keys=True)}")
    return lines


def _query_lines(a: ChatAnswer) -> list[str]:
    """The SQL, the second period's SQL, and the result table."""
    from agentic_reporting.agents.sales_chat.ask import pretty_sql, table
    lines = []
    if a.sql:
        lines.append(f"   sql ({a.model}{', repaired once' if a.sql_repaired else ''}):")
        lines.append(pretty_sql(a.sql))
    if a.compare:
        r = a.compare["second_range"]
        lines.append(f"   second period: {r['start']} to {r['end']} ({a.compare['relation']}); "
                     "the same SQL with its dates swapped in code:")
        lines.append(pretty_sql(a.compare["second_sql"]))
    if a.columns:
        lines.append(f"   result ({len(a.rows)} rows{', capped' if a.truncated else ''}):")
        lines.append(table(a.columns, a.rows))
    return lines


def _check_lines(a: ChatAnswer) -> list[str]:
    """How the answer's prose was checked, or that no model wrote it."""
    if a.check:
        return [f"   answer check: {'ok' if a.check['ok'] else 'FAILED'}, "
                f"{a.check['numbers_checked']} numbers checked ({a.answer_mode})"]
    if a.status == "answered" and a.route != "documents":
        return [f"   answer: {a.answer_mode} (no model call for the prose)"]
    return []


def render(a: ChatAnswer) -> str:
    """The answer as plain text for the command line."""
    lines = [f"[{a.status}] {a.text}"]
    lines += [_option_line(o) for o in a.options]
    lines += [f"   assumed: {s}" for s in a.assumptions]
    if a.join_path:
        lines.append(f"   joins: {'; '.join(a.join_path)}")
    lines += [f"   source: [{c['id']}] {c['title']}" for c in a.citations]
    lines += _tool_lines(a)
    lines += _query_lines(a)
    lines += _check_lines(a)
    lines.append(f"   tokens {a.input_tokens} in / {a.output_tokens} out · ${a.cost_usd:.6f} · "
                 f"{a.latency_ms} ms")
    return "\n".join(lines)
