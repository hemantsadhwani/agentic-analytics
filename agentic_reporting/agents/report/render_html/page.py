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


def render_html(state: dict[str, Any]) -> str:
    spec = state["spec"]
    queries = state.get("queries", {})
    sections = [(sec, checked_section(state, sec), queries.get(sec["id"], {})) for sec in spec["sections"]]
    checked = sum(cs["checked"] for _, cs, _ in sections)
    unverified = sum(len(cs["removed"]) for _, cs, _ in sections)
    period = report_period(sections) or (state.get("generated_at") or "")[:10]

    lead, decide, cards = [], [], []
    for sec, cs, q in sections:
        if sec.get("kind") == "kpis":
            lead.append(tiles_html(sec, q) + f'<div class="summary">{prose_html(cs["text"], cs["failure"], cs["rules"])}</div>')
        elif sec.get("kind") == "decisions":
            n = len(q.get("rows", []))
            decide.append(f'<section class="card decide" aria-labelledby="h-{esc(sec["id"])}">'
                          f'<h2 id="h-{esc(sec["id"])}">{esc(sec["heading"])} <span class="count">{n}</span></h2>'
                          f'{decisions_html(q)}<div class="prose">{prose_html(cs["text"], cs["failure"], cs["rules"])}</div></section>')
        else:
            cards.append(card_html(state, sec, cs, q))

    sources = []
    for sec, cs, _ in sections:
        used = [k for k in cs["used"] if is_number(cs["facts"].get(k))]
        if used:
            sources.append(f'<h3>{esc(sec["heading"])}</h3><table><tbody>' + "".join(
                f'<tr><td><code>{esc(k)}</code></td><td class="num">{esc(repr(cs["facts"][k]) if isinstance(cs["facts"][k], float) else cs["facts"][k])}</td></tr>'
                for k in used) + "</tbody></table>")
    budget = state.get("budget") or {}
    prov = [f'{source_label(state)} <code>{esc(state.get("spec_name", "?"))}</code> version <code>sha256:{esc((state.get("spec_version") or "?")[:12])}</code>',
            f'model <code>{esc(state.get("model_label") or state.get("provider") or "?")}</code>',
            f'cost ${float(budget.get("spent_usd") or 0.0):.4f} ({int(budget.get("llm_calls") or 0)} model calls, list-price estimate)',
            f'data <code>{esc(state.get("db_path", "?"))}</code> (read-only)',
            f'generated {esc(state.get("generated_at", "?"))}']
    if state.get("thread"):
        prov.append(f'thread <code>{esc(state["thread"])}</code>')
    warn = (f'<p class="banner"><span aria-hidden="true">▲</span> {unverified} number(s) could not be traced to a query '
            f'result and were replaced with <mark>{esc(MARK)}</mark>.</p>') if unverified else ""
    broken = rules_not_met(state)
    if broken:
        warn += (f'<p class="banner"><span aria-hidden="true">▲</span> {broken} rule(s) of this report were not '
                 f'met; each is shown under its section ("{RULE_PREFIX}").</p>')
    rules = f"<span>·</span><span>{rules_not_met_text(state)}</span>" if state.get("skill") else ""
    title = f"{spec['title']}, {period}" if period else spec["title"]
    return PAGE.format(
        title=esc(title), heading=esc(spec["title"]), period=esc(period),
        description=esc(spec.get("description") or ""), status=status_html(state),
        checked=checked, unverified=unverified, rules=rules, warn=warn, lead="".join(lead),
        decide="".join(decide), cards="".join(cards),
        sources="".join(sources) or "<p>No numbers used.</p>",
        provenance=" · ".join(prov), css=CSS, js=JS)
