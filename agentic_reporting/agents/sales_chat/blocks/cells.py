"""Reading a result's columns and cells: what each column holds, and its name in plain words."""

from __future__ import annotations

import re
from typing import Any

from agentic_reporting.agents.sales_chat.blocks.contract import Number

TIME_WORDS = {"year", "month", "quarter", "period", "date", "week"}
_TIME_VALUE = re.compile(r"^\d{4}(?:-\d{2}(?:-\d{2})?|-Q[1-4])?$")


def is_plain_number(v: Any) -> bool:
    """An int or a float; True and False are not numbers here."""
    return isinstance(v, int | float) and not isinstance(v, bool)


def words_of_name(column: str) -> list[str]:
    """``EnglishProductCategoryName`` → [English, Product, Category, Name]; ``total_sales`` → 2."""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", column).replace("_", " ").split()


def human(column: str) -> str:
    """A column name as words, deterministically: ``EnglishProductCategoryName`` → "Product
    Category"; ``SalesTerritoryRegion`` → "Sales Territory Region"; ``month`` → "month"."""
    w = words_of_name(column)
    if len(w) > 1 and w[0] == "English":
        w = w[1:]
    if len(w) > 1 and w[-1] == "Name":
        w = w[:-1]
    return " ".join(w) or column


def _time_by_name(column: str) -> bool:
    w = [x.lower() for x in words_of_name(column)]
    return bool(w) and len(w) <= 2 and w[-1] in TIME_WORDS


def classify_columns(columns: list[str], rows: list[list[Any]]) -> dict[str, list[int]]:
    """Each column is ``time`` (by name, or every value YYYY / YYYY-MM / YYYY-MM-DD / YYYY-Qn),
    ``num`` (every value a number), ``label`` (anything else), or ``empty`` (all None)."""
    out: dict[str, list[int]] = {"time": [], "num": [], "label": [], "empty": []}
    for i, c in enumerate(columns):
        vals = [r[i] for r in rows if i < len(r) and r[i] is not None]
        if not vals:
            out["empty"].append(i)
        elif (_time_by_name(c) and all(isinstance(v, str) or (isinstance(v, int)
                                                                and not isinstance(v, bool))
                                       for v in vals)) or \
                all(isinstance(v, str) and _TIME_VALUE.match(v) for v in vals):
            out["time"].append(i)
        elif all(is_plain_number(v) for v in vals):
            out["num"].append(i)
        else:
            out["label"].append(i)
    return out


def column_values(rows: list[list[Any]], i: int) -> list[Any]:
    """Every row's cell in column ``i``; None where a row is too short."""
    return [r[i] if i < len(r) else None for r in rows]


def varying_columns(rows: list[list[Any]], idx: list[int]) -> list[int]:
    """The columns of ``idx`` that hold more than one value."""
    return [i for i in idx if len({repr(v) for v in column_values(rows, i)}) > 1]


def range_label(r: dict[str, Any] | None) -> str | None:
    """A period as "start to end"; a single day once; None when there is no period."""
    if not r or not r.get("start"):
        return None
    start, end = str(r["start"]), str(r.get("end") or r["start"])
    return start if start == end else f"{start} to {end}"


def cell_text(v: Any) -> str:
    """A cell as a label; an empty one reads "(blank)"."""
    return "(blank)" if v is None else str(v)


def measure_label(body: dict[str, Any]) -> str | None:
    """The governed metric's label; on the forecast route, the governed-metric "Understood
    as" line (units sold, forecast), else the tool's unit."""
    metric = body.get("metric") or {}
    if metric.get("label"):
        return str(metric["label"])
    for line in body.get("understood") or []:
        if line.get("source") == "governed metric" and line.get("meaning"):
            return str(line["meaning"])
    unit = (body.get("forecast_meta") or {}).get("unit")
    return str(unit) if unit else None


def number_or_none(v: Any) -> Number | None:
    """The value when it is a number, else None: a chart leaves a gap there."""
    return v if is_plain_number(v) else None


def numbers_in(rows: list[list[Any]], i: int) -> list[Number | None]:
    """Column ``i`` as a chart draws it: its numbers, and None for anything else."""
    return [number_or_none(v) for v in column_values(rows, i)]
