"""What every chart shares: its width, its legend, its tooltips and the shape of a bar."""

from __future__ import annotations

import json

from agentic_reporting.agents.report.render_html.formats import esc

W = 500                                   # chart viewBox width, close to a half-page card, so text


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
