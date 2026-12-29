"""A section's figure and its table twin: the chart its spec asks for, and the rows as numbers."""

from __future__ import annotations

from typing import Any

from agentic_reporting.agents.report.render_html.bar_charts import bar_chart, hbar_chart
from agentic_reporting.agents.report.render_html.formats import (
    column_format,
    esc,
    full,
    month_label,
    year_and_month,
)
from agentic_reporting.agents.report.render_html.line_chart import line_chart
from agentic_reporting.data.query import is_number

CHARTS = {"line": line_chart, "band": line_chart, "hbar": hbar_chart, "bar": bar_chart}


def chart_html(q: dict[str, Any], ch: dict[str, Any]) -> str:
    """The section's chart as a figure, or one line saying why it is not drawn."""
    cols, rows = q.get("columns", []), q.get("rows", [])
    missing = [c for c in [ch["x"], *ch["y"], *(ch.get("band") or [])] if c not in cols]
    if missing:
        return f'<p class="note">Chart not drawn: the query has no column {esc(", ".join(missing))}.</p>'
    if not rows:
        return '<p class="note">Chart not drawn: the query returned no rows.</p>'
    cap = f'<figcaption>{esc(ch["caption"])}</figcaption>' if ch.get("caption") else ""
    return f'<figure>{CHARTS[ch["type"]](cols, rows, ch)}{cap}</figure>'


def table_html(q: dict[str, Any], fmt_hint: dict[str, str] | None = None) -> str:
    """The section's rows as a folded table; empty when there are none."""
    cols, rows = q.get("columns", []), q.get("rows", [])
    if not rows:
        return ""
    fmts = {c: (fmt_hint or {}).get(c) or column_format(c) for c in cols}
    head = "".join(f"<th>{esc(c)}</th>" for c in cols)
    body = "".join("<tr>" + "".join(
        f'<td class="{"num" if is_number(v) else ""}">{esc(full(v, fmts[c]) if is_number(v) else (month_label(v) if year_and_month(v) else v))}</td>'
        for c, v in zip(cols, r, strict=True)) + "</tr>" for r in rows)
    return (f'<details class="tableview"><summary>Show the numbers ({len(rows)} row'
            f'{"s" if len(rows) != 1 else ""})</summary><div class="scroll"><table><thead><tr>{head}'
            f"</tr></thead><tbody>{body}</tbody></table></div></details>")
