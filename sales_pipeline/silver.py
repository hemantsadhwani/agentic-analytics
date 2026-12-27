"""Silver: typed rows, one id for each thing, repeats and bad rows set aside.

Files are read in the order they arrived. Each line ends in exactly one of three places:
the silver table, the quarantine or the repeats. The balance step counts that this is so.

A row with a known id and other values is a correction or a mistake, and code cannot tell which. It
waits. When a person accepts its file, the file's row takes the place of the earlier one, and the
earlier row moves to the quarantine with the reason ``replaced``.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from sales_pipeline.clean import BadRow, Row, RowReader, line_width, raw_lines
from sales_pipeline.contract import FACT, Contract, Table
from sales_pipeline.history import SalesHistory
from sales_pipeline.parquet import table_key, write_rows
from sales_pipeline.raw import RawFile
from sales_pipeline.storage import Store
from samples.load_adventureworks import SOURCE_COLUMNS

Rows = dict[tuple[Any, ...], Row]       # key values -> row
REPLACED = "replaced"                   # the one quarantine reason that asks nothing of a person


@dataclass
class FileRows:
    """One file while it is read. ``seen``: rows of earlier files. ``ids``: every id met in this file."""
    raw_file: RawFile
    accepted: bool
    seen: Rows
    new: Rows = field(default_factory=dict)
    ids: Rows = field(default_factory=dict)
    replaced: list[Row] = field(default_factory=list)


@dataclass(frozen=True)
class Parents:
    """The ids a table's rows may belong to: those that are there, and those that wait in quarantine."""
    there: set[tuple[Any, ...]]
    waiting: set[tuple[Any, ...]]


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
        self.accepted = accepted            # file ids a person looked at and called true
        self.silver = Silver()
        self.ids: dict[str, set[Any]] = {}
        self.waiting: dict[str, list[Row]] = {}         # what could be read of the rows in quarantine
        self.waiting_ids: dict[str, set[Any]] = {}

    def build(self, files: list[RawFile]) -> Silver:
        for table in self.contract.tables:
            seen: Rows = {}
            self.waiting[table.silver] = []
            history = self._history(table)
            parents = Parents(self._parents(table, self.silver.tables), self._parents(table, self.waiting))
            for raw_file in (f for f in files if f.source_table in table.files):
                file = FileRows(raw_file, raw_file.id in self.accepted, seen)
                self._add_file(table, file, parents, history)
            self.silver.tables[table.silver] = list(seen.values())
            self.ids[table.silver] = {key[0] for key in seen}
            self.waiting_ids[table.silver] = {row.get(table.key[0]) for row in self.waiting[table.silver]}
        return self.silver

    def _history(self, table: Table) -> SalesHistory | None:
        if table.silver != FACT:
            return None
        return SalesHistory(self.contract.limits, self.silver.tables["product"])

    @staticmethod
    def _parents(table: Table, tables: dict[str, list[Row]]) -> set[tuple[Any, ...]]:
        """The ids in ``tables`` this table's rows can belong to; empty when it belongs to nothing."""
        parent = table.belongs_to
        if parent is None:
            return set()
        return {tuple(row.get(c) for c in parent.columns) for row in tables[parent.table]
                if all(row.get(name) == value for name, value in parent.where.items())}

    def _add_file(self, table: Table, file: FileRows, parents: Parents,
                  history: SalesHistory | None) -> None:
        """Put each line of one file in its place, then check the share of bad rows."""
        lines, waiting, with_parent = 0, len(self.silver.quarantine), 0
        data = self.store.get(file.raw_file.raw_key) or b""
        reader = RowReader(table, file.raw_file.source_table, self._width(file, data))
        for line in raw_lines(data):
            lines += 1
            row: Row = {}
            try:
                row = reader.read(line)
                self._check_codes(table, row, parents)
                self._place(table, row | {"raw_file": file.raw_file.sha256, "raw_row": line.number}, file)
            except BadRow as bad:
                with_parent += bad.with_parent
                self.waiting[table.silver].append(row or reader.readable(line))
                if history and bad.reason == "id_conflict" and (odd := history.odd_price(row)):
                    bad.detail += f"; odd_price: {odd}"     # said before a person accepts the correction
                self._set_aside(file.raw_file, line.number, bad)
        if history is not None:
            self._check_history(file, history)
        self._check_share(file.raw_file, len(self.silver.quarantine) - waiting - with_parent, lines)
        for old in file.replaced:       # after the share: a correction is not a bad row
            self._replace(file, old)
        file.seen |= file.new

    def _width(self, file: FileRows, data: bytes) -> int:
        """How many fields a line must have. A person may accept a few more at the end, never many:
        a file with all its rows on one line is not a file with new columns."""
        known = len(SOURCE_COLUMNS[file.raw_file.source_table])
        width = line_width(data) if file.accepted else known
        return width if known < width <= known + self.contract.limits.extra_fields else known

    def _check_codes(self, table: Table, row: Row, parents: Parents) -> None:
        """Every row it names must be there. If each missing one only waits, so does this row."""
        missing: dict[str, bool] = {}           # what is not there -> is it in quarantine?
        for column, parent in table.refs.items():
            if row[column] is not None and row[column] not in self.ids[parent]:
                missing[f"{column} is not in {parent}"] = row[column] in self.waiting_ids[parent]
        belongs = table.belongs_to
        if belongs and (wanted := tuple(row[c] for c in belongs.columns)) not in parents.there:
            name = f"{' and '.join(belongs.columns)} are not in {belongs.table}"
            missing[name] = wanted in parents.waiting
        if missing:
            detail = min(missing, key=lambda name: missing[name])       # its own fault first
            raise BadRow("unknown_code", detail, with_parent=all(missing.values()))

    def _place(self, table: Table, row: Row, file: FileRows) -> None:
        """A new id is kept; the same row again is a repeat; the same id with other values waits,
        or, from an accepted file, takes the place of the earlier file's row."""
        key = tuple(row[name] for name in table.key)
        in_this_file = file.ids.get(key)
        first = in_this_file or file.seen.get(key)
        if first is None:
            file.new[key] = file.ids[key] = row
            return
        different = [c.name for c in table.columns if row[c.name] != first[c.name]]
        if not different:
            file.ids[key] = first
            self.silver.repeats.append({
                "source_table": file.raw_file.source_table, "raw_file": row["raw_file"],
                "raw_row": row["raw_row"], "first_raw_file": first["raw_file"],
                "first_raw_row": first["raw_row"]})
        elif file.accepted and in_this_file is None:
            file.new[key] = file.ids[key] = row
            file.replaced.append(first)
        else:
            raise BadRow("id_conflict", f"same id as an earlier row, different {', '.join(different[:3])}")

    def _replace(self, file: FileRows, old: Row) -> None:
        bad = BadRow(REPLACED, "a later file corrected this row and a person accepted it")
        self.silver.quarantine.append(self._waiting(file.raw_file.source_table, old["raw_file"],
                                                    old["raw_row"], bad))

    def _check_history(self, file: FileRows, history: SalesHistory) -> None:
        keys, rows = list(file.new), list(file.new.values())
        if not file.accepted:
            for position, bad in history.odd_rows(rows).items():
                self._set_aside(file.raw_file, rows[position]["raw_row"], bad)
                self.waiting[FACT].append(rows[position])
                del file.new[keys[position]]
        history.forget(file.replaced)
        history.add(list(file.new.values()))

    @staticmethod
    def _waiting(source_table: str, sha256: str, raw_row: int, bad: BadRow) -> Row:
        return {"source_table": source_table, "raw_file": sha256, "raw_row": raw_row,
                "reason": bad.reason, "detail": bad.detail}

    def _set_aside(self, raw_file: RawFile, raw_row: int, bad: BadRow) -> None:
        self.silver.quarantine.append(self._waiting(raw_file.source_table, raw_file.sha256, raw_row, bad))

    def _check_share(self, raw_file: RawFile, bad: int, lines: int) -> None:
        limit = self.contract.limits.bad_row_share
        if bad > limit * lines:
            self.silver.over_limit.append(
                f"{raw_file.id}: {bad} of {lines} rows are bad ({bad / lines:.1%}, limit {limit:.0%})")


def newly_waiting(rows: list[Row], live_rows: list[Row]) -> str:
    """The rows in quarantine that the live version does not have there, counted; empty when none."""
    def place(row: Row) -> tuple[Any, ...]:
        return (row["source_table"], row["raw_file"], row["raw_row"])

    known = {place(row) for row in live_rows}
    new = Counter(f"{row['source_table']} {row['reason']}" for row in rows
                  if row["reason"] != REPLACED and place(row) not in known)
    if not new:
        return ""
    count = sum(new.values())
    kinds = ", ".join(f"{kind}: {times}" for kind, times in new.most_common(5))
    return f"{count} more row{'s wait' if count > 1 else ' waits'} in quarantine ({kinds})"


def write_silver(store: Store, contract: Contract, version: str, silver: Silver) -> None:
    """Every silver table of one version. Writing it again writes the same files."""
    rows = {**silver.tables, "sales_quarantine": silver.quarantine, "sales_repeats": silver.repeats}
    for name, columns in contract.silver_columns().items():
        write_rows(store, table_key("silver", version, name), columns, rows[name])
