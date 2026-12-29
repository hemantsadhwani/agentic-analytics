"""The two bar charts: bars across for names, bars up for periods."""

from __future__ import annotations

from typing import Any

from agentic_reporting.agents.report.render_html.formats import (
    _month,
    compact,
    esc,
    full,
    month_label,
    nice_ticks,
)
from agentic_reporting.agents.report.render_html.svg import W, _hbar_path, _legend, _tip, _vbar_path
from agentic_reporting.data.query import is_number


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
