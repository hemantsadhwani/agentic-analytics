"""The line chart: a line per measure over time, with an optional shaded range behind."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agentic_reporting.agents.report.render_html.formats import (
    MONTHS,
    _month,
    compact,
    esc,
    full,
    month_label,
    nice_ticks,
)
from agentic_reporting.agents.report.render_html.svg import W, _legend, _tip
from agentic_reporting.data.query import is_number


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
