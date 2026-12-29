"""Render the checked report as one self-contained HTML page, built for a two-minute read.

Order on the page: headline tiles and a two-line summary, then "Needs a decision", then one
card per section with its chart, its checked prose and its numbers as a table.

**Every number on the page is a query value.** Tiles, chart marks, axis ticks and tables are
drawn by this module from the section's rows; the model only writes the prose, and the prose
goes through the same checker as the Markdown report (``render.checked_section``): an
unsupported number is replaced with ``[unverified]``. The rules that decide what "needs a
decision" are the section's SQL, not the model.

**Self-contained.** Inline CSS, inline SVG, one small inline script for hover tooltips. No
fonts, scripts or images from the network, so the page works in private mode, attaches to an
email, and prints. Light and dark themes follow the reader's system setting.

Chart rules (thin marks, one axis, legend for two or more series, colours validated for
colour-blind readers, a table twin for every chart) follow the data-viz method in
``docs/guide``; text never wears a series colour.
"""

from agentic_reporting.agents.report.render_html.figures import chart_html
from agentic_reporting.agents.report.render_html.formats import compact, full, nice_ticks
from agentic_reporting.agents.report.render_html.page import render_html
from agentic_reporting.agents.report.render_html.parts import report_period, tiles_html

__all__ = [
    "chart_html", "compact", "full", "nice_ticks", "render_html", "report_period", "tiles_html",
]
