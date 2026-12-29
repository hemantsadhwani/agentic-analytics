"""The parts of the page: headline tiles, decisions, the status, the prose and one card per section."""

from __future__ import annotations

from typing import Any

from agentic_reporting.agents.report.render import MARK, RULE_PREFIX, forecast_line
from agentic_reporting.agents.report.render_html.figures import chart_html, table_html
from agentic_reporting.agents.report.render_html.formats import (
    column_format,
    compact,
    esc,
    full,
    month_label,
    shift_month,
    year_and_month,
)
from agentic_reporting.data.query import is_number

SEVERITY = {"critical": ("Critical", "▲"), "warning": ("Warning", "●"), "info": ("Note", "○")}


def prose_html(text: str | None, failure: str | None, rules: list[str] | None = None) -> str:
    """The checked prose; under it, one "Rule not met" line per skill rule it still breaks."""
    if text is None:
        return f'<p class="note">Not drafted: {esc(failure)}.</p>'
    paras = [p.strip() for p in text.split("\n\n") if p.strip()]
    return "".join("<p>" + esc(p).replace(esc(MARK), f'<mark title="This number could not be traced to a query result">{esc(MARK)}</mark>') + "</p>"
                   for p in paras) + "".join(
        f'<p class="rule"><span aria-hidden="true">▲</span> {RULE_PREFIX}: {esc(r)}</p>' for r in rules or [])


def report_period(sections: list[tuple[dict[str, Any], Any, dict[str, Any]]]) -> str | None:
    """The page heading, from the first row of the headline (kpis) section: its ``month``
    column ("2013-11" is shown as "November 2013"), else its ``period`` column, shown as
    written ("Q3 2013"). None when there is neither; the caller then shows the run date."""
    for sec, _, q in sections:
        if sec.get("kind") == "kpis" and q.get("rows"):
            row = dict(zip(q.get("columns", []), q["rows"][0], strict=True))
            if year_and_month(row.get("month")):
                return month_label(row["month"], long=True)
            if isinstance(row.get("period"), str) and row["period"].strip():
                return row["period"].strip()
    return None


def _delta_html(change: float, tile: dict[str, Any], label: str) -> str:
    """One change under a headline number: an arrow, the size, and whether it is good news."""
    unit = " pts" if tile.get("change_format") == "pts" else "%"
    if change == 0:
        cls, arrow, word = "flat", "■", "flat"
    else:
        cls = "good" if (change > 0) == tile.get("up_is_good", True) else "bad"
        arrow, word = ("▲", "up") if change > 0 else ("▼", "down")
    return (f'<li class="{cls}"><span aria-hidden="true">{arrow}</span>'
            f'<span class="sr">{word}</span> {abs(change):,.1f}{unit} <span class="vs">{esc(label)}</span></li>')


def tiles_html(sec: dict[str, Any], q: dict[str, Any]) -> str:
    """The headline tiles, each with its change against the last period and a year ago."""
    cols, rows = q.get("columns", []), q.get("rows", [])
    if not rows:
        return '<p class="note">No headline row returned.</p>'
    row = dict(zip(cols, rows[0], strict=True))
    month = row.get("month")
    prior_lab = f"vs {month_label(shift_month(month, -1))}" if year_and_month(month) else "vs last period"
    year_lab = f"vs {month_label(shift_month(month, -12))}" if year_and_month(month) else "vs a year ago"
    if isinstance(row.get("prior_period"), str):          # a report that is not monthly names
        prior_lab = f"vs {row['prior_period']}"           # its own periods ("Q2 2013")
    if isinstance(row.get("year_ago_period"), str):
        year_lab = f"vs {row['year_ago_period']}"
    out = []
    for t in sec["tiles"]:
        v = row.get(t["value"])
        deltas = [_delta_html(row[col], t, lab)
                  for col, lab in ((t.get("vs_prior"), prior_lab), (t.get("vs_year"), year_lab))
                  if col and is_number(row.get(col))]
        out.append(f'<div class="tile"><div class="tlabel">{esc(t["label"])}</div>'
                   f'<div class="tvalue" title="{esc(full(v, t.get("format", "count")))}">'
                   f'{esc(compact(v, t.get("format", "count")) if is_number(v) else "–")}</div>'
                   f'<ul class="deltas">{"".join(deltas)}</ul></div>')
    return f'<div class="tiles">{"".join(out)}</div>'


def decisions_html(q: dict[str, Any]) -> str:
    """The list of what needs a decision, or one line that says nothing does."""
    cols, rows = q.get("columns", []), q.get("rows", [])
    if not rows:
        return '<p class="allclear"><span aria-hidden="true">✓</span> No rule flagged anything this month.</p>'
    items = []
    for r in rows:
        row = dict(zip(cols, r, strict=True))
        sev = str(row.get("severity") or "info").lower()
        label, icon = SEVERITY.get(sev, SEVERITY["info"])
        figs = [f'{esc(c.removesuffix("_pct").replace("_", " "))} '
                f'<span title="{esc(full(v, column_format(c)))}">{esc(compact(v, column_format(c)))}</span>'
                for c, v in row.items() if c not in ("severity", "area", "issue", "threshold")
                and is_number(v)]
        items.append(f'<li class="item {esc(sev)}"><span class="chip {esc(sev)}"><span aria-hidden="true">{icon}</span> {label}</span>'
                     f'<div><div class="area">{esc(row.get("area"))}</div><div class="issue">{esc(row.get("issue"))}</div>'
                     f'<div class="figs">{" · ".join(figs)}</div></div></li>')
    return f'<ul class="items">{"".join(items)}</ul>'


def status_html(state: dict[str, Any]) -> str:
    """Where the report stands: approved, rejected, published without review, or waiting."""
    a = state.get("approval")
    if a == "approved":
        return f'<span class="status ok">Approved by {esc(state.get("decided_by"))}</span>'
    if a == "rejected":
        return '<span class="status bad">Rejected, not published</span>'
    if a and a.startswith("auto"):
        return '<span class="status warn">Published without review (--no-gate)</span>'
    return '<span class="status warn">Draft, awaiting approval</span>'


def card_html(state: dict[str, Any], sec: dict[str, Any], cs: dict[str, Any], q: dict[str, Any]) -> str:
    """One section card: chart, checked prose, forecast provenance (if any), the numbers table.
    A forecast section the server could not answer shows only its "Not drafted" line."""
    ch = sec.get("chart")
    unavailable = sec["id"] in (state.get("fetch_failures") or {})
    fmt_hint = {c: ch.get("format", "count") for c in [*ch["y"], *(ch.get("band") or [])]} if ch else None
    chart = chart_html(q, ch) if ch and not unavailable else ""
    meta = (state.get("forecast_meta") or {}).get(sec["id"])
    prov = f'<p class="prov">{esc(forecast_line(meta))}</p>' if meta else ""
    return (f'<section class="card" aria-labelledby="h-{esc(sec["id"])}">'
            f'<h2 id="h-{esc(sec["id"])}">{esc(sec["heading"])}</h2>{chart}'
            f'<div class="prose">{prose_html(cs["text"], cs["failure"], cs["rules"])}</div>{prov}{table_html(q, fmt_hint)}</section>')
