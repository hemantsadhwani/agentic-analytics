"""The whole page from the report's state."""

from __future__ import annotations

from typing import Any

from agentic_reporting.agents.report.render import (
    MARK,
    RULE_PREFIX,
    checked_section,
    rules_not_met,
    rules_not_met_text,
    source_label,
)
from agentic_reporting.agents.report.render_html.formats import esc
from agentic_reporting.agents.report.render_html.parts import (
    card_html,
    decisions_html,
    prose_html,
    report_period,
    status_html,
    tiles_html,
)
from agentic_reporting.agents.report.render_html.template import CSS, JS, PAGE
from agentic_reporting.data.query import is_number

# One section as the page needs it: its spec, its checked text, its rows.
Section = tuple[dict[str, Any], dict[str, Any], dict[str, Any]]


def _prose(checked: dict[str, Any]) -> str:
    """The checked text of a section, with the rules it still breaks."""
    return prose_html(checked["text"], checked["failure"], checked["rules"])


def _decide_html(sec: dict[str, Any], checked: dict[str, Any], q: dict[str, Any]) -> str:
    """The "Needs a decision" section: how many items, the items, the prose."""
    return (f'<section class="card decide" aria-labelledby="h-{esc(sec["id"])}">'
            f'<h2 id="h-{esc(sec["id"])}">{esc(sec["heading"])} <span class="count">{len(q.get("rows", []))}</span></h2>'
            f'{decisions_html(q)}<div class="prose">{_prose(checked)}</div></section>')


def _fact_row(key: str, value: Any) -> str:
    """One number the text used: the name of its fact and the exact value."""
    shown = repr(value) if isinstance(value, float) else value
    return f'<tr><td><code>{esc(key)}</code></td><td class="num">{esc(shown)}</td></tr>'


def _sources_html(sections: list[Section]) -> str:
    """Per section, the facts its text used; one sentence when the page used none."""
    tables = []
    for sec, checked, _ in sections:
        facts = checked["facts"]
        used = [k for k in checked["used"] if is_number(facts.get(k))]
        if used:
            rows = "".join(_fact_row(k, facts[k]) for k in used)
            tables.append(f'<h3>{esc(sec["heading"])}</h3><table><tbody>{rows}</tbody></table>')
    return "".join(tables) or "<p>No numbers used.</p>"


def _provenance_html(state: dict[str, Any]) -> str:
    """The footer line: which spec, model, cost, data and run made this page."""
    budget = state.get("budget") or {}
    parts = [f'{source_label(state)} <code>{esc(state.get("spec_name", "?"))}</code> version <code>sha256:{esc((state.get("spec_version") or "?")[:12])}</code>',
             f'model <code>{esc(state.get("model_label") or state.get("provider") or "?")}</code>',
             f'cost ${float(budget.get("spent_usd") or 0.0):.4f} ({int(budget.get("llm_calls") or 0)} model calls, list-price estimate)',
             f'data <code>{esc(state.get("db_path", "?"))}</code> (read-only)',
             f'generated {esc(state.get("generated_at", "?"))}']
    if state.get("thread"):
        parts.append(f'thread <code>{esc(state["thread"])}</code>')
    return " · ".join(parts)


def _banners_html(state: dict[str, Any], unverified: int) -> str:
    """The warnings above the report: numbers with no source, and rules not met."""
    out = ""
    if unverified:
        out += (f'<p class="banner"><span aria-hidden="true">▲</span> {unverified} number(s) could not be traced to a query '
                f'result and were replaced with <mark>{esc(MARK)}</mark>.</p>')
    broken = rules_not_met(state)
    if broken:
        out += (f'<p class="banner"><span aria-hidden="true">▲</span> {broken} rule(s) of this report were not '
                f'met; each is shown under its section ("{RULE_PREFIX}").</p>')
    return out


def render_html(state: dict[str, Any]) -> str:
    """The report as one self-contained HTML page: headline, decisions, one card per section."""
    spec = state["spec"]
    queries = state.get("queries", {})
    sections = [(sec, checked_section(state, sec), queries.get(sec["id"], {})) for sec in spec["sections"]]
    unverified = sum(len(checked["removed"]) for _, checked, _ in sections)
    period = report_period(sections) or (state.get("generated_at") or "")[:10]

    lead, decide, cards = [], [], []
    for sec, checked, q in sections:
        if sec.get("kind") == "kpis":
            lead.append(tiles_html(sec, q) + f'<div class="summary">{_prose(checked)}</div>')
        elif sec.get("kind") == "decisions":
            decide.append(_decide_html(sec, checked, q))
        else:
            cards.append(card_html(state, sec, checked, q))

    rules = f"<span>·</span><span>{rules_not_met_text(state)}</span>" if state.get("skill") else ""
    title = f"{spec['title']}, {period}" if period else spec["title"]
    return PAGE.format(
        title=esc(title), heading=esc(spec["title"]), period=esc(period),
        description=esc(spec.get("description") or ""), status=status_html(state),
        checked=sum(checked["checked"] for _, checked, _ in sections), unverified=unverified,
        rules=rules, warn=_banners_html(state, unverified), lead="".join(lead),
        decide="".join(decide), cards="".join(cards), sources=_sources_html(sections),
        provenance=_provenance_html(state), css=CSS, js=JS)
