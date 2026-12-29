"""Render the checked report as Markdown. Unsupported numbers never reach the page.

Each section's final text goes through ``check.redact``: any number that does not match a
fact of that section's query is replaced with ``[unverified]`` and listed in the returned
``unverified`` records. The Sources block lists, per section, every fact the text used
(fact key -> the exact value the query returned), derived by the checker, not by the model.

A section whose rows came from a forecast tool gets one more line under its text, the
forecast's provenance (``forecast_line``): which run, model and data made those numbers.

A report skill's own rules (``checks.yaml``, ADR-0017) cannot be fixed by hiding a number.
A rule a section still breaks after the repair is printed under that section as
"Rule not met: ..." and counted in the summary line, next to the unverified count.
"""

from __future__ import annotations

from typing import Any

from agentic_reporting.core.check import redact, scan, with_row_count
from agentic_reporting.data.query import is_number

MARK = "[unverified]"
FORECAST_PREFIX = "Forecast run"
RULE_PREFIX = "Rule not met"
SKILL_RULE = "skill rule: "


def broken_rules(state: dict[str, Any], sid: str) -> list[str]:
    """The skill rules a section still breaks, in plain words (no "skill rule:" prefix)."""
    problems = ((state.get("checks") or {}).get(sid) or {}).get("skill_problems") or []
    return [p.removeprefix(SKILL_RULE) for p in problems]


def rules_not_met(state: dict[str, Any]) -> int:
    """How many skill rules are broken across the report (0 for a plain spec)."""
    return sum(len(c.get("skill_problems") or []) for c in (state.get("checks") or {}).values())


def rules_not_met_text(state: dict[str, Any]) -> str:
    """The count in words: "1 rule not met", "0 rules not met", "2 rules not met"."""
    n = rules_not_met(state)
    return f"{n} rule not met" if n == 1 else f"{n} rules not met"


def _value(v: Any) -> str:
    return repr(v) if isinstance(v, float) else str(v)


def checked_section(state: dict[str, Any], sec: dict[str, Any]) -> dict[str, Any]:
    """One section after the checker: the redacted text (or None if not drafted), the fact
    keys the text used, the numbers removed, how many numbers were checked, and the facts.
    Both renderers (Markdown and HTML) use this, so they can never disagree."""
    sid = sec["id"]
    q = state.get("queries", {}).get(sid, {"facts": {}, "dates_ok": []})
    facts = with_row_count(q.get("facts", {}), len(q.get("rows", [])))
    dates_ok = q.get("dates_ok", [])
    d = state.get("drafts", {}).get(sid)
    if not d:
        return {"text": None, "failure": state.get("draft_failures", {}).get(sid, "no draft"),
                "used": [], "removed": [], "checked": 0, "facts": facts, "rules": []}
    hits = scan(d["text"], facts, dates_ok)
    text, removed = redact(d["text"], facts, dates_ok, MARK)
    used = sorted({h.fact_key for h in hits if h.fact_key and "[" in h.fact_key},
                  key=lambda k: (k.split("[")[0], int(k.split("[")[1].rstrip("]"))))
    return {"text": text, "failure": None, "used": used, "removed": removed,
            "checked": len(hits), "facts": facts, "rules": broken_rules(state, sid)}


def forecast_line(meta: dict[str, Any]) -> str:
    """``Forecast run 52f0b025 · model ses v3 · trained through 2013-11 · data f0d5b852c7f0``,
    plus the tool's note if it has one. Shown under a forecast section in both renderers, so a
    reader can tell which batch run a forecast number came from."""
    data = str(meta.get("data_hash") or "?").removeprefix("sha256:")[:12]
    parts = [f"{FORECAST_PREFIX} {str(meta.get('run_id') or '?')[:8]}",
             f"model {meta.get('model_name', '?')} v{meta.get('model_version', '?')}",
             f"trained through {meta.get('trained_through', '?')}", f"data {data}"]
    if meta.get("note"):
        parts.append(str(meta["note"]))
    return " · ".join(parts)


def forecast_lines(state: dict[str, Any], sid: str) -> list[str]:
    """The Markdown lines for a section's forecast provenance (none for a SQL section)."""
    meta = (state.get("forecast_meta") or {}).get(sid)
    return [f"_{forecast_line(meta)}_", ""] if meta else []


def render(state: dict[str, Any]) -> tuple[str, list[dict[str, str]], int]:
    """Return ``(markdown, unverified records, numbers_checked)`` for the current state."""
    spec = state["spec"]
    body: list[str] = []
    sources: list[str] = []
    unverified: list[dict[str, str]] = []
    checked = 0
    for sec in spec["sections"]:
        sid = sec["id"]
        cs = checked_section(state, sec)
        body += [f"## {sec['heading']}", ""]
        if cs["text"] is None:
            body += [f"_Not drafted: {cs['failure']}._", ""] + forecast_lines(state, sid)
            continue
        checked += cs["checked"]
        unverified += [{"section": sid, "token": t} for t in cs["removed"]]
        body += [cs["text"], ""] + [f"> **{RULE_PREFIX}:** {r}" for r in cs["rules"]]
        body += ([""] if cs["rules"] else []) + forecast_lines(state, sid)
        used, facts = cs["used"], cs["facts"]
        if used:
            sources += [f"### {sec['heading']}", "", "| fact | value |", "|---|---|"]
            sources += [f"| `{k}` | {_value(facts[k])} |" for k in used if is_number(facts[k])]
            sources.append("")

    head = [
        f"# {spec['title']}",
        "",
        f"_Generated {state.get('generated_at', '?')} · "
        f"{source_label(state)} `{state.get('spec_name', '?')}` · "
        f"data `{state.get('db_path', '?')}` (read-only) · {checked} numbers checked · "
        f"{len(unverified)} unverified" + (f" · {rules_not_met_text(state)}"
                                           if state.get("skill") else "") + "_",
        "",
    ]
    if rules_not_met(state):
        head += [f"> **{rules_not_met(state)} rule(s) of this report were not met**; each is "
                 f'shown under its section ("{RULE_PREFIX}").', ""]
    if unverified:
        per: dict[str, int] = {}
        for u in unverified:
            per[u["section"]] = per.get(u["section"], 0) + 1
        # The unverified values themselves are deliberately NOT printed on the page (the
        # reviewer saw them at the gate, and the audit/checkpoint keeps them).
        head += [f"> **{len(unverified)} number(s) could not be traced to a query result and "
                 f"were replaced with `{MARK}`** in: "
                 + ", ".join(f"{sid} ({n})" for sid, n in per.items()), ""]
    tail = ["---", "", "## Sources", "",
            "Every number above matched (within 0.5%) a cell returned by that section's "
            "read-only SQL query or forecast tool.", ""] + (sources or ["_No numbers used._", ""])
    tail += ["---", "", footer_line(state)]
    return "\n".join(head + body + tail).rstrip() + "\n", unverified, checked


def source_label(state: dict[str, Any]) -> str:
    """``skill`` for a report skill (ADR-0017), else ``spec``. The version beside it is the
    sha256 of the spec's bytes, or of every file in the skill's folder."""
    return "skill" if state.get("skill") else "spec"


def footer_line(state: dict[str, Any]) -> str:
    """Provenance: spec or skill version (sha256), provider/model, cost, decision."""
    budget = state.get("budget") or {}
    version = (state.get("spec_version") or "?")[:12]
    parts = [f"{source_label(state)} `{state.get('spec_name', '?')}` version `sha256:{version}`",
             f"provider `{state.get('model_label') or state.get('provider') or '?'}`",
             f"cost ${float(budget.get('spent_usd') or 0.0):.4f} "
             f"({int(budget.get('llm_calls') or 0)} llm calls, list-price estimate)"]
    if state.get("approval"):
        parts.append(f"decision `{state['approval']}` by `{state.get('decided_by') or '?'}`")
    if state.get("thread"):
        parts.append(f"thread `{state['thread']}`")
    return "_" + " · ".join(parts) + "_"
