"""Silver: typed rows, one id for each thing, repeats and bad rows set aside.

Files are read in the order they arrived. Each line ends in exactly one of three places:
the silver table, the quarantine or the repeats. The balance step counts that this is so.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sales_pipeline.clean import BadRow, Row, RowReader, line_width, raw_lines
from sales_pipeline.contract import FACT, Contract, Table
from sales_pipeline.history import SalesHistory
from sales_pipeline.parquet import table_key, write_rows
from sales_pipeline.raw import RawFile
from sales_pipeline.storage import Store

Rows = dict[tuple[Any, ...], Row]       # key values -> row


@dataclass
class Silver:
    """The rows of every silver table, and the files with too many bad rows."""
    tables: dict[str, list[Row]] = field(default_factory=dict)
    quarantine: list[Row] = field(default_factory=list)
    repeats: list[Row] = field(default_factory=list)
    over_limit: list[str] = field(default_factory=list)


class SilverBuilder:
    """Builds one version of silver from the files in use."""

    def __init__(self, store: Store, contract: Contract, accepted: set[str]) -> None:
        self.store = store
        self.contract = contract
        self.accepted = accepted            # file ids whose unusual values a person called true
        self.silver = Silver()
        self.ids: dict[str, set[Any]] = {}

    def build(self, files: list[RawFile]) -> Silver:
        for table in self.contract.tables:
            seen: Rows = {}
            history = self._history(table)
            for raw_file in (f for f in files if f.source_table in table.files):
                self._add_file(table, raw_file, seen, history)
            self.silver.tables[table.silver] = list(seen.values())
            self.ids[table.silver] = {key[0] for key in seen}
        return self.silver

    def _history(self, table: Table) -> SalesHistory | None:
        if table.silver != FACT:
            return None
        return SalesHistory(self.contract.limits, self.silver.tables["product"])

    def _add_file(self, table: Table, raw_file: RawFile, seen: Rows,
                  history: SalesHistory | None) -> None:
        """Put each line of one file in its place, then check the share of bad rows."""
        lines, waiting = 0, len(self.silver.quarantine)
        new: Rows = {}
        data = self.store.get(raw_file.raw_key) or b""
        reader = RowReader(table, raw_file.source_table, line_width(data))
        for line in raw_lines(data):
            lines += 1
            try:
                row = reader.read(line)
                self._check_codes(table, row)
                row |= {"raw_file": raw_file.sha256, "raw_row": line.number}
                self._place(table, row, raw_file, [seen, new])
            except BadRow as bad:
                self._set_aside(raw_file, line.number, bad)
        if history is not None:
            self._check_history(raw_file, new, history)
        seen |= new
        self._check_share(raw_file, len(self.silver.quarantine) - waiting, lines)

    def _check_codes(self, table: Table, row: Row) -> None:
        for column, parent in table.refs.items():
            if row[column] is not None and row[column] not in self.ids[parent]:
                raise BadRow("unknown_code", f"{column} {row[column]} is not in {parent}")

    def _place(self, table: Table, row: Row, raw_file: RawFile, earlier: list[Rows]) -> None:
        """A new id is kept; the same row again is a repeat; the same id with other values waits."""
        key = tuple(row[name] for name in table.key)
        first = next((rows[key] for rows in earlier if key in rows), None)
        if first is None:
            earlier[-1][key] = row
            return
        different = [c.name for c in table.columns if row[c.name] != first[c.name]]
        if different:
            raise BadRow("id_conflict", f"same id as an earlier row, different {', '.join(different[:3])}")
        self.silver.repeats.append({
            "source_table": raw_file.source_table, "raw_file": raw_file.sha256, "raw_row": row["raw_row"],
            "first_raw_file": first["raw_file"], "first_raw_row": first["raw_row"]})

    def _check_history(self, raw_file: RawFile, new: Rows, history: SalesHistory) -> None:
        keys, rows = list(new), list(new.values())
        if raw_file.id not in self.accepted:
            for position, bad in history.odd_rows(rows).items():
                self._set_aside(raw_file, rows[position]["raw_row"], bad)
                del new[keys[position]]
        history.add(list(new.values()))

    def _set_aside(self, raw_file: RawFile, raw_row: int, bad: BadRow) -> None:
        self.silver.quarantine.append({"source_table": raw_file.source_table, "raw_file": raw_file.sha256,
                                       "raw_row": raw_row, "reason": bad.reason, "detail": bad.detail})

    def _check_share(self, raw_file: RawFile, bad: int, lines: int) -> None:
        limit = self.contract.limits.bad_row_share
        if bad > limit * lines:
            self.silver.over_limit.append(
                f"{raw_file.id}: {bad} of {lines} rows are bad ({bad / lines:.1%}, limit {limit:.0%})")


def write_silver(store: Store, contract: Contract, version: str, silver: Silver) -> None:
    """Every silver table of one version. Writing it again writes the same files."""
    rows = {**silver.tables, "sales_quarantine": silver.quarantine, "sales_repeats": silver.repeats}
    for name, columns in contract.silver_columns().items():
        write_rows(store, table_key("silver", version, name), columns, rows[name])
