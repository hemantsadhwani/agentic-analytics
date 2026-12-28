"""The balance: count the rows and add the money again, from the stored files, not from memory.

    rows in raw     = silver + quarantine + repeats     for each file
    rows in silver  = rows in gold                      for each table
    money in silver = money in gold                     exact, all four decimals

``check`` reads what a reader will read, so a lost file or a half-written table is found here.

It does not trust the parser. It counts the lines with Python's own ``bytes.splitlines`` and never asks
``clean.py`` where a line ends. A second count, of the ``|`` characters, needs no idea of a line at all:
two rows read as one leave twice the separators.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Any

import pyarrow.compute as pc

from sales_pipeline.contract import FACT, Contract
from sales_pipeline.parquet import read_rows, read_table, table_key
from sales_pipeline.raw import RawFile
from sales_pipeline.storage import Store, get_json, put_json
from samples.load_adventureworks import SOURCE_COLUMNS

RECORDS = "ops/run_balance/"
HALF_A_CENT = Decimal("0.005")
ByFile = Counter[tuple[str, str]]       # (table, raw file) -> rows


@dataclass
class Balance:
    """The counts and sums of one version. ``problems`` is empty when everything adds up."""
    rows_raw: int = 0
    rows_silver: int = 0
    rows_quarantine: int = 0
    rows_repeats: int = 0
    rows_gold: int = 0
    money_silver: str = "0"
    money_gold: str = "0"
    money_monthly: str = "0"
    problems: list[str] = field(default_factory=list)

    @property
    def balanced(self) -> bool:
        return not self.problems


def count_raw_lines(data: bytes) -> int:
    """Lines that are not blank. Blank: nothing but the ASCII space characters, as in ``clean.py``."""
    return sum(1 for line in data.removeprefix(b"\xef\xbb\xbf").splitlines() if line.strip())


def separator_problem(data: bytes, lines: int, in_a_line: int, extra: int = 0) -> str:
    """Do the ``|`` characters of the file make this many lines? Empty when they do.

    ``extra``: how many more every line may have, all the same number, in a file a person accepted.
    """
    found = data.count(b"|")
    if found in {lines * (in_a_line + more) for more in range(extra + 1)}:
        return ""
    return f"{found} separators, but {lines} rows of {in_a_line} make {lines * in_a_line}"


def _silver_by_file(store: Store, contract: Contract, version: str) -> ByFile:
    out: ByFile = Counter()
    for table in contract.tables:
        found = read_table(store, table_key("silver", version, table.silver), ["raw_file"])
        for raw_file, rows in Counter(found["raw_file"].to_pylist()).items():
            out[(table.silver, raw_file)] = rows
    return out


def _side_by_file(store: Store, version: str, side_table: str) -> ByFile:
    found = read_table(store, table_key("silver", version, side_table), ["source_table", "raw_file"])
    return Counter(zip(found["source_table"].to_pylist(), found["raw_file"].to_pylist(), strict=True))


def _odd_shapes(store: Store, version: str) -> set[tuple[str, str]]:
    """Files with a line of another width. Their separators prove nothing: the odd line waits already."""
    names = ["source_table", "raw_file", "reason"]
    rows = read_rows(store, table_key("silver", version, "sales_quarantine"), names)
    return {(row["source_table"], row["raw_file"]) for row in rows if row["reason"] == "bad_shape"}


def check_silver(store: Store, contract: Contract, version: str, files: list[RawFile],
                 accepted: set[str]) -> Balance:
    """Each raw line is in exactly one place. Also the counts of a run that stopped after silver."""
    balance, odd = Balance(), _odd_shapes(store, version)
    silver = _silver_by_file(store, contract, version)
    waiting = _side_by_file(store, version, "sales_quarantine")
    repeats = _side_by_file(store, version, "sales_repeats")
    for raw_file in files:
        table = contract.table_of_file(raw_file.source_table)
        data = store.get(raw_file.raw_key) or b""
        in_raw = count_raw_lines(data)
        in_silver = silver[(table.silver if table else "", raw_file.sha256)]
        side_key = (raw_file.source_table, raw_file.sha256)
        balance.rows_raw += in_raw
        balance.rows_silver += in_silver
        balance.rows_quarantine += waiting[side_key]
        balance.rows_repeats += repeats[side_key]
        if in_raw != in_silver + waiting[side_key] + repeats[side_key]:
            balance.problems.append(
                f"{raw_file.source_table}: {in_raw} raw rows, but {in_silver} silver + "
                f"{waiting[side_key]} quarantine + {repeats[side_key]} repeats")
        if side_key not in odd:
            separators = len(SOURCE_COLUMNS[raw_file.source_table]) - 1
            extra = contract.limits.extra_fields if raw_file.id in accepted else 0
            if problem := separator_problem(data, in_raw, separators, extra):
                balance.problems.append(f"{raw_file.source_table}: {problem}")
    balance.money_silver = str(_sum(store, table_key("silver", version, FACT), "sales_amount"))
    return balance


def _sum(store: Store, key: str, column: str) -> Decimal:
    total = pc.sum(read_table(store, key, [column])[column]).as_py()
    return Decimal(0) if total is None else Decimal(total)


def _check_money(store: Store, version: str, balance: Balance) -> None:
    fact, monthly = table_key("gold", version, "fact_sales"), table_key("gold", version, "monthly_sales")
    in_silver = Decimal(balance.money_silver)
    in_gold, in_months = _sum(store, fact, "sales_amount"), _sum(store, monthly, "total_sales")
    balance.money_gold = str(in_gold)
    balance.money_monthly = str(in_months)
    if in_silver != in_gold:
        balance.problems.append(f"money in silver is {in_silver}, in gold {in_gold}")
    groups = read_table(store, monthly, ["month"]).num_rows
    if abs(in_months - in_gold) > HALF_A_CENT * groups:      # each month row is rounded to the cent
        balance.problems.append(f"monthly_sales adds up to {in_months}, fact_sales to {in_gold}")
    units, month_units = _sum(store, fact, "order_quantity"), _sum(store, monthly, "total_units")
    if units != month_units:
        balance.problems.append(f"monthly_sales has {month_units} units, fact_sales {units}")


def _check_tables(store: Store, contract: Contract, version: str, balance: Balance) -> None:
    for table in contract.tables:
        in_silver = read_table(store, table_key("silver", version, table.silver), ["raw_row"]).num_rows
        in_gold = read_table(store, table_key("gold", version, table.gold), ["raw_row"]).num_rows
        balance.rows_gold += in_gold
        if in_silver != in_gold:
            balance.problems.append(f"{table.gold}: {in_gold} rows, but {in_silver} in silver")


def check(store: Store, contract: Contract, version: str, files: list[RawFile],
          accepted: set[str] | None = None) -> Balance:
    """Recount one version. A missing file is a problem, not a crash."""
    balance = Balance()
    try:
        balance = check_silver(store, contract, version, files, accepted or set())
        _check_tables(store, contract, version, balance)
        _check_money(store, version, balance)
    except FileNotFoundError as error:
        balance.problems.append(str(error))
    return balance


def publish_problem(store: Store, contract: Contract, state: dict[str, Any]) -> str:
    """Why this run may not publish; empty when its own record says balanced and gold is still the same.

    ``refused`` is a balanced version too: publish wrote it, and is asked again."""
    record = get_json(store, f"{RECORDS}{state['run_id']}.json") or {}
    if record.get("version") != state["version"] or record.get("status") not in ("balanced", "refused"):
        return f"this run has no balanced record for {state['version']}"
    try:
        rows = sum(read_table(store, table_key("gold", state["version"], t.gold), ["raw_row"]).num_rows
                   for t in contract.tables)
        money = _sum(store, table_key("gold", state["version"], "fact_sales"), "sales_amount")
    except FileNotFoundError as error:
        return str(error)
    if (rows, str(money)) != (record["rows_gold"], record["money_gold"]):
        return (f"gold has {rows} rows and {money}, but {record['rows_gold']} rows and "
                f"{record['money_gold']} when it was balanced")
    return ""


def save_record(store: Store, state: dict[str, Any], status: str, message: str = "",
                balance: Balance | None = None) -> None:
    """The run's one row in ``run_balance``. Later steps replace it with the newer status."""
    key = f"{RECORDS}{state['run_id']}.json"
    record = get_json(store, key) or asdict(Balance())
    if balance is not None:
        record |= asdict(balance)
    record.pop("problems", None)
    record |= {"run_id": state["run_id"], "version": state.get("version", ""), "status": status,
               "started_at": state["started_at"], "message": message[:1000]}
    put_json(store, key, record)
