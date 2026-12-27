"""One raw line becomes one typed row, or a bad row with its reason. Money is ``Decimal``, never a float."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from sales_pipeline.contract import Column, Table
from samples.load_adventureworks import SOURCE_COLUMNS

Row = dict[str, Any]
_DECIMAL = re.compile(r"decimal\((\d+),(\d+)\)")
# Two source columns are floating-point numbers (0.05 is written 5.0000000000000003E-2). Noise this
# small is rounded away; a value that really has more decimals is a bad value.
FLOAT_NOISE = Decimal("0.000000001")


@dataclass(frozen=True)
class RawLine:
    """One line of a raw file. ``number`` counts from 1, blank lines included."""
    number: int
    fields: list[str]


class BadRow(ValueError):
    """The row waits in quarantine. ``reason`` is a short code from the contract."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


def raw_lines(data: bytes) -> Iterator[RawLine]:
    """The lines of a ``|``-separated file without quotes or a header; blank lines are left out."""
    for number, line in enumerate(data.decode("utf-8-sig").split("\n"), start=1):
        if line.strip():
            yield RawLine(number, line.rstrip("\r").split("|"))


def line_width(data: bytes) -> int:
    """How many fields most lines have. A new column at the end makes every line wider."""
    widths = Counter(line.count("|") + 1 for line in data.decode("utf-8-sig").split("\n") if line.strip())
    return widths.most_common(1)[0][0]


def _decimal(text: str, precision: int, scale: int) -> Decimal:
    number = Decimal(text)
    if not number.is_finite():
        raise ValueError("not a number")
    rounded = number.quantize(Decimal(1).scaleb(-scale))
    if abs(rounded - number) > FLOAT_NOISE:
        raise ValueError(f"more than {scale} decimals")
    if len(rounded.as_tuple().digits) > precision:
        raise ValueError("too large")
    return rounded


def typed_value(text: str, glue_type: str) -> Any:
    """The value of a non-empty field in the contract's type; ``ValueError`` if it is not one."""
    if glue_type == "string":
        return text
    if glue_type == "bigint":
        return int(text)
    if glue_type == "date":
        return date.fromisoformat(text[:10])
    parts = _DECIMAL.fullmatch(glue_type)
    if parts is None:
        raise TypeError(f"the contract has a type nobody reads: {glue_type}")
    return _decimal(text, int(parts[1]), int(parts[2]))


class RowReader:
    """Reads the lines of one source file into rows of its silver table."""

    def __init__(self, table: Table, source_table: str, width: int) -> None:
        self.width = width
        self.known = len(SOURCE_COLUMNS[source_table])
        self.constants = table.files[source_table].set
        positions = {name: i for i, name in enumerate(SOURCE_COLUMNS[source_table])}
        self.columns = [(c, positions.get(c.source or "")) for c in table.columns]

    def read(self, line: RawLine) -> Row:
        """The typed row, or ``BadRow``. Extra columns at the end of every line are ignored."""
        if len(line.fields) != self.width or self.width < self.known:
            raise BadRow("bad_shape", f"{len(line.fields)} fields, expected {max(self.width, self.known)}")
        return {column.name: self._value(column, position, line) for column, position in self.columns}

    def _value(self, column: Column, position: int | None, line: RawLine) -> Any:
        if position is None:
            return self.constants.get(column.name)      # not in this file: a constant, or empty
        text = line.fields[position].strip()
        if text == "" or text.upper() == "NULL":
            if column.optional:
                return None
            raise BadRow("bad_value", f"{column.name} is empty")
        try:
            return typed_value(text, column.type)
        except (ValueError, InvalidOperation):
            raise BadRow("bad_value", f"{column.name} is not a {column.type}: {text[:40]!r}") from None
