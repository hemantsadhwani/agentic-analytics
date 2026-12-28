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
# The only forms the source writes. ASCII digits, so "1_0", "1e3" and digits of other scripts are bad values.
_WHOLE = re.compile(r"-?[0-9]{1,18}")
_NUMBER = re.compile(r"-?([0-9]+(\.[0-9]+)?|\.[0-9]+)(E-[0-9]{1,3})?")
_DAY = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2})( 00:00:00(\.0+)?)?")
_LINE_END = re.compile(r"\r\n|\n|\r")
BLANK = " \t\r\n\v\f"         # a line of only these is blank; the balance has the same meaning
# Two source columns are floating-point numbers (0.05 is written 5.0000000000000003E-2). Noise this
# small is rounded away; a value that really has more decimals is a bad value.
FLOAT_NOISE = Decimal("0.000000001")


@dataclass(frozen=True)
class RawLine:
    """One line of a raw file. ``number`` counts from 1, blank lines included."""
    number: int
    fields: list[str]


class BadRow(ValueError):
    """The row waits in quarantine. ``reason`` is a short code from the contract.

    ``with_parent``: nothing is wrong with the row itself, the row it belongs to waits."""

    def __init__(self, reason: str, detail: str, with_parent: bool = False) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail
        self.with_parent = with_parent


def raw_lines(data: bytes) -> Iterator[RawLine]:
    """The lines of a ``|``-separated file without quotes or a header; blank lines are left out."""
    for number, line in enumerate(_LINE_END.split(data.decode("utf-8-sig")), start=1):
        if line.strip(BLANK):
            yield RawLine(number, line.split("|"))


def line_width(data: bytes) -> int:
    """How many fields most lines have. Asked only for a file a person accepted."""
    return Counter(len(line.fields) for line in raw_lines(data)).most_common(1)[0][0]


def _matched(form: re.Pattern[str], text: str) -> re.Match[str]:
    found = form.fullmatch(text)
    if found is None:
        raise ValueError("not in the form the source writes")
    return found


def _decimal(text: str, precision: int, scale: int) -> Decimal:
    number = Decimal(_matched(_NUMBER, text)[0])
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
        return int(_matched(_WHOLE, text)[0])
    if glue_type == "date":
        return date.fromisoformat(_matched(_DAY, text)[1])
    parts = _DECIMAL.fullmatch(glue_type)
    if parts is None:
        raise TypeError(f"the contract has a type nobody reads: {glue_type}")
    return _decimal(text, int(parts[1]), int(parts[2]))


class RowReader:
    """Reads the lines of one source file into rows of its silver table.

    ``width`` is how many fields a line must have: the known number, or more in a file a person accepted
    after looking at it. The fields after the known ones are then ignored.
    """

    def __init__(self, table: Table, source_table: str, width: int) -> None:
        self.width = max(width, len(SOURCE_COLUMNS[source_table]))
        self.constants = table.files[source_table].set
        self.required = {c.name for c in table.columns if not c.optional}
        self.required |= set(table.files[source_table].required)
        positions = {name: i for i, name in enumerate(SOURCE_COLUMNS[source_table])}
        self.columns = [(c, positions.get(c.source or "")) for c in table.columns]

    def read(self, line: RawLine) -> Row:
        """The typed row, or ``BadRow``. No message holds a value of the row: it could be personal."""
        if len(line.fields) != self.width:
            raise BadRow("bad_shape", f"{len(line.fields)} fields, expected {self.width}")
        return {column.name: self._value(column, position, line) for column, position in self.columns}

    def readable(self, line: RawLine) -> Row:
        """The values of a bad row that can be read, so its children can be told from rows without a
        parent. None in a line of another width: its fields could stand in the wrong place."""
        row: Row = {}
        for column, position in self.columns if len(line.fields) == self.width else []:
            try:
                row[column.name] = self._value(column, position, line)
            except BadRow:
                continue
        return row

    def _value(self, column: Column, position: int | None, line: RawLine) -> Any:
        if column.name in self.constants:
            return self.constants[column.name]
        if position is None:
            if column.name in self.required:
                raise BadRow("bad_value", f"{column.name} is not in this file")
            return None                 # an internet file has no store
        text = line.fields[position].strip()
        if text == "" or text.upper() == "NULL":
            if column.name in self.required:
                raise BadRow("bad_value", f"{column.name} is empty")
            return None
        try:
            return typed_value(text, column.type)
        except (ValueError, InvalidOperation):
            raise BadRow("bad_value", f"{column.name} is not a {column.type}") from None
