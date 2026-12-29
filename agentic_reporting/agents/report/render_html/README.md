# The report as a web page

One function, `render_html`, turns a run's state into one HTML page. The page needs nothing from the network: its
style, its charts (**SVG**, drawings written as text) and its one small script are inside it. Every number drawn comes
from the rows, never from the model.

## Start reading here
1. `page.py`: `render_html`, the page from top to bottom.
2. `parts.py`: the tiles, the decisions, the section cards.
3. `line_chart.py`: how one chart is drawn.

## The flow
1. `page.py` takes each section with its checked text and its rows.
2. The headline section becomes tiles; the decisions section becomes a list; every other section becomes a card.
3. A card asks `figures.py` for its chart and for the same rows as a table.
4. `figures.py` picks the chart the spec names: `line_chart.py` or `bar_charts.py`.
5. `page.py` adds the warnings, the sources and the footer, and fills `template.py`.

## The files
| File | What it is |
|---|---|
| `page.py` | The whole page, its warnings, its sources and its footer |
| `parts.py` | Tiles, decisions, status, prose, one card per section |
| `figures.py` | A section's chart, and its rows as a table |
| `line_chart.py` | Lines over time, with an optional shaded range |
| `bar_charts.py` | Bars across for names, bars up for periods |
| `svg.py` | What the charts share: width, colours, legend, tooltip, bar shapes |
| `formats.py` | Numbers, months and text as the page shows them |
| `template.py` | The HTML frame, the CSS and the script |
