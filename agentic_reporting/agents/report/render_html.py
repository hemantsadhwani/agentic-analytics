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

from __future__ import annotations

import html
import json
import math
from dataclasses import dataclass
from typing import Any

from agentic_reporting.agents.report.render import (
    MARK,
    RULE_PREFIX,
    checked_section,
    forecast_line,
    rules_not_met,
    rules_not_met_text,
    source_label,
)
from agentic_reporting.data.query import is_number

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August",
               "September", "October", "November", "December"]
SEVERITY = {"critical": ("Critical", "▲"), "warning": ("Warning", "●"), "info": ("Note", "○")}
W = 500                                   # chart viewBox width, close to a half-page card, so text
                                          # renders near its set size


def esc(v: Any) -> str:
    return html.escape("" if v is None else str(v), quote=True)


# --- numbers ------------------------------------------------------------------------------

def _month(v: Any) -> tuple[int, int] | None:
    s = str(v)
    if len(s) == 7 and s[4] == "-" and s[:4].isdigit() and s[5:].isdigit():
        return int(s[:4]), int(s[5:])
    return None


def month_label(v: Any, long: bool = False) -> str:
    ym = _month(v)
    if not ym:
        return str(v)
    y, m = ym
    return f"{MONTH_NAMES[m - 1]} {y}" if long else f"{MONTHS[m - 1]} {y}"


def shift_month(v: Any, months: int) -> str | None:
    ym = _month(v)
    if not ym:
        return None
    n = ym[0] * 12 + ym[1] - 1 + months
    return f"{n // 12}-{n % 12 + 1:02d}"


def compact(v: float, fmt: str) -> str:
    """Auto-compact: 1,284 / 12.9K / $4.2M. For tiles and axis ticks."""
    if fmt == "pct":
        return f"{v:.1f}%"
    if fmt == "pts":
        return f"{v:+.1f} pts"
    a = abs(v)
    if a == 0:
        return "$0" if fmt == "usd" else "0"
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if a >= div and a >= 10_000:              # in full under 10,000: 2,267 not 2.27K
            s = f"{v / div:.2f}".rstrip("0").rstrip(".") if a < 10 * div else f"{v / div:.1f}".rstrip("0").rstrip(".")
            return f"{'$' if fmt == 'usd' else ''}{s}{suf}"
    s = f"{v:,.0f}" if fmt != "usd" or a >= 100 else f"{v:,.2f}"
    return f"{'$' if fmt == 'usd' else ''}{s}"


def full(v: Any, fmt: str) -> str:
    """The query value as written, with separators: for tables and tooltips."""
    if v is None:
        return "–"
    if not is_number(v):
        return str(v)
    if fmt == "usd":
        return f"${v:,.2f}"
    if fmt == "pct":
        return f"{v:,.1f}%"
    if fmt == "pts":
        return f"{v:+,.1f} pts"
    return f"{v:,}" if isinstance(v, int) else f"{v:,.2f}".rstrip("0").rstrip(".")


def column_format(col: str, default: str = "count") -> str:
    c = col.lower()
    if c.endswith("_pts"):
        return "pts"
    if c.endswith("_pct") or c.endswith("_share"):
        return "pct"
    if any(w in c for w in ("sales", "revenue", "amount", "cost", "margin_usd", "price")):
        return "usd"
    return default


def nice_ticks(hi: float, n: int = 4) -> list[float]:
    """0 to a clean maximum in about ``n`` steps (1, 2, 2.5, 5 x 10^k)."""
    if hi <= 0:
        return [0.0, 1.0]
    raw = hi / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    top = math.ceil(hi / step) * step
    return [round(i * step, 10) for i in range(int(round(top / step)) + 1)]


# --- charts -------------------------------------------------------------------------------

def _tip(title: str, rows: list[tuple[str, str, str]]) -> str:
    """Tooltip payload: title, then (value, series name, series class) rows."""
    return esc(json.dumps({"t": title, "r": rows}, ensure_ascii=False))


def _legend(names: list[str], classes: list[str], kind: str, band_label: str | None = None) -> str:
    """Legend for two or more series. A band chart always has one, and names its band first."""
    if len(names) < 2 and not band_label:
        return ""
    items = f'<li><span class="key band"></span>{esc(band_label)}</li>' if band_label else ""
    items += "".join(f'<li><span class="key {kind} {c}"></span>{esc(n)}</li>'
                     for n, c in zip(names, classes, strict=True))
    return f'<ul class="legend">{items}</ul>'


def band_values(cols: list[str], rows: list[list[Any]], ch: dict[str, Any]) -> list[tuple[float, float] | None]:
    """``(low, high)`` per row for a band chart, None where either end is missing; [] if no band."""
    if not ch.get("band"):
        return []
    lo, hi = cols.index(ch["band"][0]), cols.index(ch["band"][1])
    return [(r[lo], r[hi]) if is_number(r[lo]) and is_number(r[hi]) else None for r in rows]


def band_path(band: list[tuple[float, float] | None], x_at: Any, y_at: Any) -> str:
    """The shaded range as one closed shape: along the high ends left to right, then back
    along the low ends. Drawn before the lines, so it sits behind them."""
    pts = [(i, b) for i, b in enumerate(band) if b is not None]
    if not pts:
        return ""
    top = [f"{x_at(i):.1f},{y_at(high):.1f}" for i, (_, high) in pts]
    bottom = [f"{x_at(i):.1f},{y_at(low):.1f}" for i, (low, _) in reversed(pts)]
    return f'<path class="band" d="M{"L".join(top + bottom)}Z"/>'


def _hbar_path(x0: float, y0: float, w: float, h: float, r: float = 4.0) -> str:
    """A horizontal bar square at the baseline (left) with a rounded data end (right)."""
    r = min(r, w, h / 2)
    return (f"M{x0:.1f},{y0:.1f}h{max(w - r, 0):.1f}a{r},{r} 0 0 1 {r},{r}"
            f"v{h - 2 * r:.1f}a{r},{r} 0 0 1 -{r},{r}h-{max(w - r, 0):.1f}z")


def _vbar_path(x0: float, y0: float, w: float, h: float, r: float = 4.0) -> str:
    """A vertical bar: y0 is the top of the bar, the baseline at y0 + h; the top end is rounded."""
    r = min(r, h, w / 2)
    return (f"M{x0:.1f},{y0 + h:.1f}v-{max(h - r, 0):.1f}a{r},{r} 0 0 1 {r},-{r}"
            f"h{w - 2 * r:.1f}a{r},{r} 0 0 1 {r},{r}v{max(h - r, 0):.1f}z")


@dataclass(frozen=True)
class LinePlot:
    """The plot area of a line chart, in SVG units, and where a point or a value sits on it."""

    left: float
    top: float
    width: float
    height: float
    points: int
    top_tick: float

    def x_at(self, i: int) -> float:
        """The X of point ``i``; a single point sits in the middle."""
        return self.left + (self.width * i / (self.points - 1) if self.points > 1 else self.width / 2)

    def y_at(self, v: float) -> float:
        """The Y of value ``v``: 0 at the bottom of the plot, the top tick at its top."""
        return self.top + self.height - self.height * v / self.top_tick


@dataclass(frozen=True)
class LineSeries:
    """What a line chart draws: the X column, each series' name, colour class and values, the band."""

    x_index: int
    names: list[str]
    classes: list[str]
    values: list[list[Any]]
    band: list[tuple[float, float] | None]


def _line_series(cols: list[str], rows: list[list[Any]], ch: dict[str, Any]) -> LineSeries:
    """The series of a line chart read from the rows: numbers kept, anything else None."""
    x_index, ys = cols.index(ch["x"]), [cols.index(y) for y in ch["y"]]
    names = [ch.get("labels", {}).get(y, y) for y in ch["y"]]
    classes = [("s1" if i == 0 else "ctx") if ch.get("style") == "emphasis" else f"s{i + 1}"
               for i in range(len(ys))]
    values = [[r[j] if is_number(r[j]) else None for r in rows] for j in ys]
    band = band_values(cols, rows, ch)                 # [] unless the chart type is band
    return LineSeries(x_index, names, classes, values, band)


def _line_grid(plot: LinePlot, ticks: list[float], fmt: str) -> list[str]:
    """The horizontal grid lines with their tick labels, then the zero axis."""
    out = []
    for t in ticks:
        out.append(f'<line class="grid" x1="{plot.left}" x2="{plot.left + plot.width}" y1="{plot.y_at(t):.1f}" y2="{plot.y_at(t):.1f}"/>')
        out.append(f'<text class="tick" x="{plot.left - 8}" y="{plot.y_at(t) + 4:.1f}" text-anchor="end">{esc(compact(t, fmt))}</text>')
    out.append(f'<line class="axis" x1="{plot.left}" x2="{plot.left + plot.width}" y1="{plot.y_at(0):.1f}" y2="{plot.y_at(0):.1f}"/>')
    return out


def _x_tick_label(value: Any, i: int, n: int) -> str:
    """A month as "Jan", with the year on the first, the last and every January; else the value."""
    ym = _month(value)
    if not ym:
        return str(value)
    with_year = i == 0 or ym[1] == 1 or i == n - 1
    return MONTHS[ym[1] - 1] + (f" {str(ym[0])[2:]}" if with_year else "")


def _line_x_labels(plot: LinePlot, rows: list[list[Any]], xi: int, chart_height: int) -> list[str]:
    """The X tick labels: every point up to 7 points, else every other one and always the last."""
    n = plot.points
    step = 1 if n <= 7 else 2
    out = []
    for i, r in enumerate(rows):
        if i % step and i != n - 1:
            continue
        lab = _x_tick_label(r[xi], i, n)
        out.append(f'<text class="tick" x="{plot.x_at(i):.1f}" y="{chart_height - 10}" text-anchor="middle">{esc(lab)}</text>')
    return out


def _line_paths(plot: LinePlot, series: LineSeries) -> list[str]:
    """One path per series through its numeric points."""
    out = []
    for s, c in zip(series.values, series.classes, strict=True):
        pts = [(plot.x_at(i), plot.y_at(v)) for i, v in enumerate(s) if v is not None]
        if pts:
            d = "M" + "L".join(f"{x:.1f},{y:.1f}" for x, y in pts)
            out.append(f'<path class="line {c}" d="{d}"/>')
    return out


def _line_ends(plot: LinePlot, series: LineSeries, fmt: str) -> list[str]:
    """End markers and end labels (value at the end; skipped when two labels would collide)."""
    last_x = plot.x_at(plot.points - 1)
    ends = [(s[-1], c, nm) for s, c, nm in zip(series.values, series.classes, series.names, strict=True)
            if s and s[-1] is not None]
    ys_end = sorted(plot.y_at(v) for v, _, _ in ends)
    collide = any(b - a < 26 for a, b in zip(ys_end, ys_end[1:], strict=False))
    out = []
    for v, c, nm in ends:
        out.append(f'<circle class="dot {c}" cx="{last_x:.1f}" cy="{plot.y_at(v):.1f}" r="4"/>')
        if not collide:
            out.append(f'<text class="endlab" x="{last_x + 10:.1f}" y="{plot.y_at(v) - 2:.1f}">{esc(compact(v, fmt))}</text>'
                       f'<text class="endname" x="{last_x + 10:.1f}" y="{plot.y_at(v) + 12:.1f}">{esc(nm)}</text>')
    return out


def _line_hits(plot: LinePlot, rows: list[list[Any]], ch: dict[str, Any], series: LineSeries) -> list[str]:
    """One hit column per point (the crosshair finds the X), each with its tooltip."""
    n = plot.points
    fmt = ch.get("format", "count")
    out = []
    for i, r in enumerate(rows):
        x0 = plot.x_at(i) - (plot.width / (n - 1) / 2 if n > 1 else plot.width / 2)
        tip_rows = [(full(s[i], fmt), nm, c)
                    for s, nm, c in zip(series.values, series.names, series.classes, strict=True)]
        band = series.band
        if band and band[i]:
            tip_rows.append((f"{full(band[i][0], fmt)} to {full(band[i][1], fmt)}", ch.get("band_label") or "range", "band"))
        tip = _tip(month_label(r[series.x_index], long=True), tip_rows)
        out.append(f'<rect class="hit" tabindex="0" x="{max(x0, plot.left - 4):.1f}" y="{plot.top}" width="{plot.width / max(n - 1, 1):.1f}" '
                   f'height="{plot.height}" data-x="{plot.x_at(i):.1f}" data-tip="{tip}"/>')
    return out


def line_chart(cols: list[str], rows: list[list[Any]], ch: dict[str, Any]) -> str:
    """A line per measure over the X column, with an optional shaded band behind the lines."""
    series = _line_series(cols, rows, ch)
    fmt = ch.get("format", "count")
    band = series.band
    hi = max([*(v for s in series.values for v in s if v is not None), *(b[1] for b in band if b)], default=0.0)
    ticks = nice_ticks(hi)
    left, right, top, bottom = 52, 76, 14, 30        # margins of the plot area, in SVG units
    height = 240
    plot = LinePlot(left, top, W - left - right, height - top - bottom, len(rows), ticks[-1])
    out = [f'<svg viewBox="0 0 {W} {height}" class="chart" role="img" aria-label="{esc(", ".join(series.names))} by {esc(ch["x"])}">']
    out += _line_grid(plot, ticks, fmt)
    out += _line_x_labels(plot, rows, series.x_index, height)
    out.append(band_path(band, plot.x_at, plot.y_at))
    out += _line_paths(plot, series)
    out += _line_ends(plot, series, fmt)
    out.append(f'<line class="crosshair" x1="0" x2="0" y1="{top}" y2="{top + plot.height}" visibility="hidden"/>')
    out += _line_hits(plot, rows, ch, series)
    out.append("</svg>")
    return _legend(series.names, series.classes, "line", (ch.get("band_label") or "range") if band else None) + "".join(out)


def hbar_chart(cols: list[str], rows: list[list[Any]], ch: dict[str, Any]) -> str:
    xi, ys = cols.index(ch["x"]), [cols.index(y) for y in ch["y"]]
    fmt = ch.get("format", "count")
    names = [ch.get("labels", {}).get(y, y) for y in ch["y"]]
    classes = [("s1" if i == 0 else "ctx") if ch.get("style") == "emphasis" else f"s{i + 1}"
               for i in range(len(ys))]
    k = len(ys)
    bar = 16 if k == 1 else 11
    band = (bar + 14) if k == 1 else (k * bar + (k - 1) * 2 + 14)
    left, right, top = 112, 56, 22        # margins of the plot area, in SVG units
    n = len(rows)
    height = top + band * n + 6
    pw = W - left - right
    hi = max((r[j] for r in rows for j in ys if is_number(r[j])), default=0.0)
    ticks = nice_ticks(hi, 4)

    def x_at(v: float) -> float:
        return left + pw * max(v, 0) / ticks[-1]

    out = [f'<svg viewBox="0 0 {W} {height}" class="chart" role="img" aria-label="{esc(", ".join(names))} by {esc(ch["x"])}">']
    for t in ticks:
        out.append(f'<line class="grid" x1="{x_at(t):.1f}" x2="{x_at(t):.1f}" y1="{top - 4}" y2="{height - 4}"/>')
        out.append(f'<text class="tick" x="{x_at(t):.1f}" y="{top - 9}" text-anchor="middle">{esc(compact(t, fmt))}</text>')
    for i, r in enumerate(rows):
        y0 = top + i * band + 7
        name = str(r[xi])
        short = name if len(name) <= 17 else name[:16] + "…"
        out.append(f'<text class="cat" x="{left - 10}" y="{y0 + (band - 14) / 2 + 4:.1f}" text-anchor="end">{esc(short)}</text>')
        for s, j in enumerate(ys):
            v = r[j] if is_number(r[j]) else 0.0
            yb = y0 + s * (bar + 2)
            w = x_at(v) - left
            if w > 0.5:
                out.append(f'<path class="bar {classes[s]}" d="{_hbar_path(left, yb, w, bar)}"/>')
            if s == 0:                              # value at the tip, accent series only
                out.append(f'<text class="val" x="{left + w + 6:.1f}" y="{yb + bar / 2 + 4:.1f}">{esc(compact(v, fmt))}</text>')
        tip = _tip(name, [(full(r[j], fmt), nm, c) for j, nm, c in zip(ys, names, classes, strict=True)])
        out.append(f'<rect class="hit" tabindex="0" x="0" y="{y0 - 5:.1f}" width="{W}" height="{band:.1f}" data-tip="{tip}"/>')
    out.append(f'<line class="axis" x1="{left}" x2="{left}" y1="{top - 4}" y2="{height - 4}"/>')
    out.append("</svg>")
    return _legend(names, classes, "rect") + "".join(out)


def bar_chart(cols: list[str], rows: list[list[Any]], ch: dict[str, Any]) -> str:
    xi, ys = cols.index(ch["x"]), [cols.index(y) for y in ch["y"]]
    fmt = ch.get("format", "count")
    names = [ch.get("labels", {}).get(y, y) for y in ch["y"]]
    classes = [("s1" if i == 0 else "ctx") if ch.get("style") == "emphasis" else f"s{i + 1}"
               for i in range(len(ys))]
    k, n = len(ys), len(rows)
    left, right, top, bottom, height = 52, 12, 14, 30, 230        # margins and height, in SVG units
    pw, ph = W - left - right, height - top - bottom
    slot = pw / max(n, 1)
    bar = min(24.0, (slot * 0.6 - (k - 1) * 2) / k)
    hi = max((r[j] for r in rows for j in ys if is_number(r[j])), default=0.0)
    ticks = nice_ticks(hi)

    def y_at(v: float) -> float:
        return top + ph - ph * max(v, 0) / ticks[-1]

    out = [f'<svg viewBox="0 0 {W} {height}" class="chart" role="img" aria-label="{esc(", ".join(names))} by {esc(ch["x"])}">']
    for t in ticks:
        out.append(f'<line class="grid" x1="{left}" x2="{left + pw}" y1="{y_at(t):.1f}" y2="{y_at(t):.1f}"/>')
        out.append(f'<text class="tick" x="{left - 8}" y="{y_at(t) + 4:.1f}" text-anchor="end">{esc(compact(t, fmt))}</text>')
    for i, r in enumerate(rows):
        gx = left + slot * i + (slot - (k * bar + (k - 1) * 2)) / 2
        for s, j in enumerate(ys):
            v = r[j] if is_number(r[j]) else 0.0
            h = y_at(0) - y_at(v)
            if h > 0.5:
                out.append(f'<path class="bar {classes[s]}" d="{_vbar_path(gx + s * (bar + 2), y_at(v), bar, h)}"/>')
        out.append(f'<text class="tick" x="{left + slot * (i + .5):.1f}" y="{height - 10}" text-anchor="middle">{esc(month_label(r[xi]) if _month(r[xi]) else r[xi])}</text>')
        tip = _tip(str(r[xi]), [(full(r[j], fmt), nm, c) for j, nm, c in zip(ys, names, classes, strict=True)])
        out.append(f'<rect class="hit" tabindex="0" x="{left + slot * i:.1f}" y="{top}" width="{slot:.1f}" height="{ph}" data-tip="{tip}"/>')
    out.append(f'<line class="axis" x1="{left}" x2="{left + pw}" y1="{y_at(0):.1f}" y2="{y_at(0):.1f}"/>')
    out.append("</svg>")
    return _legend(names, classes, "rect") + "".join(out)


CHARTS = {"line": line_chart, "band": line_chart, "hbar": hbar_chart, "bar": bar_chart}


def chart_html(q: dict[str, Any], ch: dict[str, Any]) -> str:
    cols, rows = q.get("columns", []), q.get("rows", [])
    missing = [c for c in [ch["x"], *ch["y"], *(ch.get("band") or [])] if c not in cols]
    if missing:
        return f'<p class="note">Chart not drawn: the query has no column {esc(", ".join(missing))}.</p>'
    if not rows:
        return '<p class="note">Chart not drawn: the query returned no rows.</p>'
    cap = f'<figcaption>{esc(ch["caption"])}</figcaption>' if ch.get("caption") else ""
    return f'<figure>{CHARTS[ch["type"]](cols, rows, ch)}{cap}</figure>'


def table_html(q: dict[str, Any], fmt_hint: dict[str, str] | None = None) -> str:
    cols, rows = q.get("columns", []), q.get("rows", [])
    if not rows:
        return ""
    fmts = {c: (fmt_hint or {}).get(c) or column_format(c) for c in cols}
    head = "".join(f"<th>{esc(c)}</th>" for c in cols)
    body = "".join("<tr>" + "".join(
        f'<td class="{"num" if is_number(v) else ""}">{esc(full(v, fmts[c]) if is_number(v) else (month_label(v) if _month(v) else v))}</td>'
        for c, v in zip(cols, r, strict=True)) + "</tr>" for r in rows)
    return (f'<details class="tableview"><summary>Show the numbers ({len(rows)} row'
            f'{"s" if len(rows) != 1 else ""})</summary><div class="scroll"><table><thead><tr>{head}'
            f"</tr></thead><tbody>{body}</tbody></table></div></details>")


# --- page parts ---------------------------------------------------------------------------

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
            if _month(row.get("month")):
                return month_label(row["month"], long=True)
            if isinstance(row.get("period"), str) and row["period"].strip():
                return row["period"].strip()
    return None


def tiles_html(sec: dict[str, Any], q: dict[str, Any]) -> str:
    cols, rows = q.get("columns", []), q.get("rows", [])
    if not rows:
        return '<p class="note">No headline row returned.</p>'
    row = dict(zip(cols, rows[0], strict=True))
    month = row.get("month")
    prior_lab = f"vs {month_label(shift_month(month, -1))}" if _month(month) else "vs last period"
    year_lab = f"vs {month_label(shift_month(month, -12))}" if _month(month) else "vs a year ago"
    if isinstance(row.get("prior_period"), str):          # a report that is not monthly names
        prior_lab = f"vs {row['prior_period']}"           # its own periods ("Q2 2013")
    if isinstance(row.get("year_ago_period"), str):
        year_lab = f"vs {row['year_ago_period']}"
    out = []
    for t in sec["tiles"]:
        v = row.get(t["value"])
        deltas = []
        for col, lab in ((t.get("vs_prior"), prior_lab), (t.get("vs_year"), year_lab)):
            d = row.get(col) if col else None
            if not is_number(d):
                continue
            good = (d > 0) == t.get("up_is_good", True) if d != 0 else None
            cls = "flat" if good is None else ("good" if good else "bad")
            arrow = "▲" if d > 0 else ("▼" if d < 0 else "■")
            unit = " pts" if t.get("change_format") == "pts" else "%"
            word = "up" if d > 0 else ("down" if d < 0 else "flat")
            deltas.append(f'<li class="{cls}"><span aria-hidden="true">{arrow}</span>'
                          f'<span class="sr">{word}</span> {abs(d):,.1f}{unit} <span class="vs">{esc(lab)}</span></li>')
        out.append(f'<div class="tile"><div class="tlabel">{esc(t["label"])}</div>'
                   f'<div class="tvalue" title="{esc(full(v, t.get("format", "count")))}">'
                   f'{esc(compact(v, t.get("format", "count")) if is_number(v) else "–")}</div>'
                   f'<ul class="deltas">{"".join(deltas)}</ul></div>')
    return f'<div class="tiles">{"".join(out)}</div>'


def decisions_html(q: dict[str, Any]) -> str:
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


CSS = """
:root{color-scheme:light;--page:#f9f9f7;--surface:#fcfcfb;--ink:#0b0b0b;--ink2:#52514e;--muted:#898781;
--grid:#e1e0d9;--axis:#c3c2b7;--ring:rgba(11,11,11,.10);--s1:#2a78d6;--s2:#eb6834;--s3:#1baf7a;--ctx:#c3c2b7;
--good:#006300;--bad:#d03b3b;--critical:#d03b3b;--warning:#fab219;--info:#898781;--wash-critical:#fbeceb;--wash-warning:#fdf5e2}
@media (prefers-color-scheme:dark){:root:where(:not([data-theme="light"])){color-scheme:dark;--page:#0d0d0d;--surface:#1a1a19;
--ink:#f0efec;--ink2:#c3c2b7;--grid:#2c2c2a;--axis:#383835;--ring:rgba(255,255,255,.10);--s1:#3987e5;--s2:#d95926;--s3:#199e70;
--ctx:#5f5e59;--good:#0ca30c;--wash-critical:#2e1a1a;--wash-warning:#2e2714}}
:root[data-theme="dark"]{color-scheme:dark;--page:#0d0d0d;--surface:#1a1a19;--ink:#f0efec;--ink2:#c3c2b7;--grid:#2c2c2a;
--axis:#383835;--ring:rgba(255,255,255,.10);--s1:#3987e5;--s2:#d95926;--s3:#199e70;--ctx:#5f5e59;--good:#0ca30c;
--wash-critical:#2e1a1a;--wash-warning:#2e2714}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--ink);font:15px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}
.wrap{max-width:1080px;margin:0 auto;padding:28px 16px 48px}
header .eyebrow{color:var(--ink2);font-size:13px;letter-spacing:.02em}
header h1{font-size:30px;line-height:1.2;margin:4px 0 6px;font-weight:650}
header .desc{color:var(--ink2);margin:0 0 12px}
.meta{display:flex;flex-wrap:wrap;gap:8px;align-items:center;font-size:13px;color:var(--ink2)}
.status{display:inline-block;padding:2px 10px;border-radius:999px;border:1px solid var(--ring);font-weight:600;color:var(--ink)}
.status.ok::before{content:"✓ ";color:var(--good)} .status.warn::before{content:"● ";color:var(--warning)}
.status.bad::before{content:"✕ ";color:var(--bad)}
.banner{background:var(--wash-warning);border-radius:8px;padding:10px 14px;margin:16px 0 0}
mark{background:var(--wash-warning);color:var(--ink);padding:0 3px;border-radius:3px}
.rule{background:var(--wash-warning);border-radius:6px;padding:6px 10px;font-size:14px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:22px 0 12px}
.tile{background:var(--surface);border:1px solid var(--ring);border-radius:12px;padding:14px 16px}
.tlabel{color:var(--ink2);font-size:13px}
.tvalue{font-size:32px;font-weight:650;line-height:1.15;margin:4px 0 6px}
.deltas{list-style:none;margin:0;padding:0;font-size:13px}
.deltas li{display:flex;gap:6px;align-items:baseline}
.deltas .good span[aria-hidden]{color:var(--good)} .deltas .bad span[aria-hidden]{color:var(--bad)}
.deltas .good{color:var(--ink)} .deltas .bad{color:var(--ink)} .deltas .vs{color:var(--muted)}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}
.summary{font-size:16px;max-width:820px} .summary p{margin:6px 0}
.card{background:var(--surface);border:1px solid var(--ring);border-radius:12px;padding:18px 20px;margin:16px 0}
.card h2{font-size:18px;margin:0 0 10px;font-weight:650}
.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(460px,100%),1fr));gap:0 16px;align-items:start}
.decide{border-left:4px solid var(--critical)}
.count{display:inline-block;min-width:22px;text-align:center;font-size:13px;border-radius:999px;background:var(--wash-critical);padding:0 7px;margin-left:4px}
.items{list-style:none;padding:0;margin:0 0 10px}
.item{display:flex;gap:12px;align-items:flex-start;padding:10px 0;border-top:1px solid var(--grid)}
.item:first-child{border-top:0}
.chip{flex:0 0 auto;font-size:12px;font-weight:650;border-radius:6px;padding:2px 8px;min-width:84px}
.chip.critical{background:var(--wash-critical)} .chip.critical span{color:var(--critical)}
.chip.warning{background:var(--wash-warning)} .chip.warning span{color:#b07800}
.chip.info{background:var(--grid)}
.area{font-weight:650} .issue{color:var(--ink)} .figs{color:var(--ink2);font-size:13px;font-variant-numeric:tabular-nums}
.allclear{margin:0} .allclear span{color:var(--good)}
.prose p{margin:8px 0;max-width:780px}
.note{color:var(--muted);font-style:italic}
figure{margin:4px 0 8px}
figcaption{color:var(--muted);font-size:12px}
.legend{list-style:none;display:flex;flex-wrap:wrap;gap:16px;padding:0;margin:0 0 4px;font-size:13px;color:var(--ink2)}
.legend li{display:flex;align-items:center;gap:6px}
.key{display:inline-block}.key.line{width:16px;height:2px;border-radius:1px}.key.rect{width:10px;height:10px;border-radius:2px}
.key.s1{background:var(--s1)}.key.s2{background:var(--s2)}.key.s3{background:var(--s3)}.key.ctx{background:var(--ctx)}
.key.band{width:14px;height:10px;border-radius:2px;background:var(--s1);opacity:.28}
.prov{color:var(--muted);font-size:12px;margin:2px 0 6px}
svg.chart{width:100%;height:auto;display:block;overflow:visible}
svg .grid{stroke:var(--grid);stroke-width:1} svg .axis{stroke:var(--axis);stroke-width:1}
svg text{font:11px system-ui,-apple-system,"Segoe UI",sans-serif;fill:var(--muted);font-variant-numeric:tabular-nums}
svg .cat{fill:var(--ink2);font-size:12px} svg .val,svg .endlab{fill:var(--ink);font-size:12px;font-weight:600}
svg .endname{fill:var(--ink2);font-size:11px}
svg .line{fill:none;stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
svg .line.s1{stroke:var(--s1)} svg .line.s2{stroke:var(--s2)} svg .line.s3{stroke:var(--s3)} svg .line.ctx{stroke:var(--ctx)}
svg .dot{stroke:var(--surface);stroke-width:2} svg .dot.s1,svg .bar.s1{fill:var(--s1)} svg .dot.s2,svg .bar.s2{fill:var(--s2)}
svg .dot.s3,svg .bar.s3{fill:var(--s3)} svg .dot.ctx,svg .bar.ctx{fill:var(--ctx)}
svg .hit{fill:transparent;outline:none;cursor:default} svg .hit:focus-visible{stroke:var(--s1);stroke-width:1}
svg .crosshair{stroke:var(--axis);stroke-width:1}
svg .band{fill:var(--s1);fill-opacity:.16;stroke:none}
.tip{position:fixed;pointer-events:none;background:var(--surface);color:var(--ink);border:1px solid var(--ring);
border-radius:8px;padding:8px 10px;font-size:12px;box-shadow:0 4px 16px rgba(0,0,0,.12);z-index:9;max-width:260px}
.tip .tt{color:var(--ink2);margin-bottom:4px} .tip .tr{display:flex;align-items:center;gap:8px}
.tip .tv{font-weight:650;font-variant-numeric:tabular-nums} .tip .tn{color:var(--ink2)}
.tableview{margin-top:6px} .tableview summary{cursor:pointer;color:var(--ink2);font-size:13px}
.scroll{overflow-x:auto}
table{border-collapse:collapse;font-size:13px;margin:8px 0;min-width:50%}
th,td{text-align:left;padding:5px 10px;border-bottom:1px solid var(--grid)} th{color:var(--ink2);font-weight:600}
td.num{text-align:right;font-variant-numeric:tabular-nums}
details.sources{margin-top:24px} details.sources summary{cursor:pointer;font-weight:600}
details.sources h3{font-size:14px;margin:14px 0 2px}
footer{color:var(--muted);font-size:12px;margin-top:20px;border-top:1px solid var(--grid);padding-top:12px}
code{font:12px ui-monospace,Consolas,monospace}
@media print{body{background:#fff}.card,.tile{break-inside:avoid}.tip{display:none}}
"""

JS = """
(function(){var tip=document.createElement('div');tip.className='tip';tip.hidden=true;document.body.appendChild(tip);
function show(el,x,y){var d;try{d=JSON.parse(el.getAttribute('data-tip'))}catch(e){return}
tip.textContent='';var t=document.createElement('div');t.className='tt';t.textContent=d.t;tip.appendChild(t);
d.r.forEach(function(r){var row=document.createElement('div');row.className='tr';var k=document.createElement('span');
k.className='key line '+r[2];var v=document.createElement('span');v.className='tv';v.textContent=r[0];
var n=document.createElement('span');n.className='tn';n.textContent=r[1];row.appendChild(k);row.appendChild(v);
row.appendChild(n);tip.appendChild(row)});tip.hidden=false;
var w=tip.offsetWidth,h=tip.offsetHeight;tip.style.left=Math.min(x+14,window.innerWidth-w-8)+'px';
tip.style.top=Math.max(8,y-h-10)+'px';var svg=el.ownerSVGElement,c=svg&&svg.querySelector('.crosshair');
if(c&&el.hasAttribute('data-x')){c.setAttribute('x1',el.dataset.x);c.setAttribute('x2',el.dataset.x);c.setAttribute('visibility','visible')}}
function hide(el){tip.hidden=true;var svg=el.ownerSVGElement,c=svg&&svg.querySelector('.crosshair');if(c)c.setAttribute('visibility','hidden')}
document.querySelectorAll('[data-tip]').forEach(function(el){
el.addEventListener('pointermove',function(e){show(el,e.clientX,e.clientY)});
el.addEventListener('pointerleave',function(){hide(el)});
el.addEventListener('focus',function(){var b=el.getBoundingClientRect();show(el,b.left+b.width/2,b.top)});
el.addEventListener('blur',function(){hide(el)})})})();
"""

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>{css}</style></head>
<body><div class="wrap">
<header><div class="eyebrow">{heading}</div><h1>{period}</h1><p class="desc">{description}</p>
<div class="meta">{status}<span>{checked} numbers checked against the queries</span><span>·</span><span>{unverified} unverified</span>{rules}</div>{warn}</header>
<main>{lead}{decide}<div class="grid2">{cards}</div>
<details class="sources"><summary>Sources: every number in the text, traced to its query cell</summary>
<p>Each number in the text matched (within 0.5%) a cell returned by that section's read-only SQL query or forecast tool. Tiles, charts and tables are drawn by code from the same rows.</p>{sources}</details>
</main>
<footer>{provenance}<br>Generated by agentic-analytics: the model writes the prose; code draws every number.</footer>
</div><script>{js}</script></body></html>
"""
