"""Which figure an answer gets, by the shape of its rows. Rules pick the chart, never the model."""

from __future__ import annotations

from typing import Any

from agentic_reporting.agents.sales_chat.blocks.cells import (
    _classify,
    _measure,
    _range_label,
    _text,
    _varying,
    human,
)
from agentic_reporting.agents.sales_chat.blocks.contract import Tile
from agentic_reporting.agents.sales_chat.blocks.figures import _PCT
from agentic_reporting.agents.sales_chat.blocks.row_charts import (
    ChartContext,
    SplitColumns,
    _label_bars,
    _split,
    _time_lines,
)
from agentic_reporting.agents.sales_chat.blocks.special_charts import _compare_chart, _forecast_chart, _names


def _plain_measures(columns: list[str], nums: list[int]) -> list[int]:
    """The number columns that are not percentages; all of them when every one is."""
    return [i for i in nums if not _PCT.search(columns[i])] or nums


def _tile(body: dict[str, Any], columns: list[str], row: list[Any], kinds: dict[str, list[int]],
          measure: str | None) -> Tile:
    """One number in one row: a tile named by the row's labels and times."""
    i = kinds["num"][0]
    names = [_text(row[j]) for j in sorted(kinds["label"] + kinds["time"])]
    note = _range_label(body.get("time_range"))
    return Tile(label=", ".join(names) or measure or human(columns[i]), value=row[i],
                measure=measure or human(columns[i]), note=note)


def _rows_chart(body: dict[str, Any], columns: list[str], rows: list[list[Any]],
                kinds: dict[str, list[int]], measure: str | None) -> list[Any]:
    """Two or more rows with a number: split, time-series or bar chart, by the columns' kinds."""
    nums, times, labels = kinds["num"], kinds["time"], kinds["label"]
    context = ChartContext(measure, not body.get("rows_truncated"), body.get("data_as_of"))
    varying = _varying(rows, labels)
    plain = _plain_measures(columns, nums)
    one_label_by_time = len(times) == 1 and len(varying) == 1 and len(plain) == 1
    if one_label_by_time and not any(row[times[0]] is None for row in rows):
        return _split(columns, rows, SplitColumns(times[0], varying[0], plain[0]), context)
    if len(times) == 1 and not varying:
        return _time_lines(columns, rows, times[0], plain, context)
    if not times and len(nums) == 1 and len(labels) == 1:
        return _label_bars(columns, rows, labels[0], nums[0], context)
    return []


def _chart(body: dict[str, Any]) -> list[Any]:
    """The figure blocks for the rows, by the shape of the result (ADR-0031): at most one
    chart (or tile), with ``Kpis`` before it and a ``Share`` after it where the measure is
    additive and every row was returned."""
    columns, rows = list(body.get("columns") or []), list(body.get("rows") or [])
    if not columns or not rows:
        return []
    measure = _measure(body)
    if body.get("compare"):
        return _compare_chart(body, columns, rows, measure)
    if body.get("route") == "forecast":
        fc = _forecast_chart(body, columns, rows, measure)
        if fc is not None:
            return fc
    if body.get("route") == "graph":
        return _names(columns, rows, bool(body.get("rows_truncated")))
    kinds = _classify(columns, rows)
    if len(rows) == 1 and len(kinds["num"]) == 1:
        return [_tile(body, columns, rows[0], kinds, measure)]
    if len(rows) < 2 or not kinds["num"]:
        return []
    return _rows_chart(body, columns, rows, kinds, measure)
