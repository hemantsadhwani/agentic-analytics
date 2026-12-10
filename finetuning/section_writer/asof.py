"""A copy of the warehouse "as it was" at the end of a past month.

The report SQL finds its own month: the last month both sales channels have orders for
(``skills/_shared/sql/_complete_through.sql``). So to write the Jan 2012 report, give it a
copy of the warehouse that stops at 31 Jan 2012. Nothing in the report changes.

    python -m finetuning.section_writer.asof --month 2012-01 --out .finetune/asof/2012-01.sqlite
    python -m agentic_reporting.run --skill monthly-business-review --db .finetune/asof/2012-01.sqlite

The copy is a normal file; the report opens it read-only, as it opens the real one.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sqlite3
import sys
from pathlib import Path

from finetuning.section_writer import config

ROOT = Path(__file__).resolve().parents[2]
WAREHOUSE = ROOT / "samples" / "adventureworks.sqlite"
_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def check_month(month: str) -> str:
    if not isinstance(month, str) or not _MONTH.match(month):
        raise ValueError(f"month must be YYYY-MM, got {month!r}")
    return month


def next_month(month: str) -> str:
    y, m = map(int, check_month(month).split("-"))
    return f"{y + m // 12}-{m % 12 + 1:02d}"


def months(first: str = config.REPLAY_FIRST, last: str = config.TEST_LAST) -> list[str]:
    """Every month from ``first`` to ``last``, both included: 2012-01 ... 2013-11 is 23."""
    out, m = [], check_month(first)
    while m <= check_month(last):
        out.append(m)
        m = next_month(m)
    return out


def make_asof_db(month: str, out: str | Path, src: str | Path = WAREHOUSE) -> Path:
    """Copy ``src`` to ``out`` and delete every order after the end of ``month``."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, out)
    cut = f"{next_month(month)}-01"
    con = sqlite3.connect(out)
    try:
        for table in config.ASOF_TABLES:
            con.execute(f'DELETE FROM "{table}" WHERE "{config.ASOF_DATE_COLUMN}" >= ?', (cut,))
        con.commit()
    finally:
        con.close()
    return out


def data_month(skill: str, db: str | Path) -> str | None:
    """The period a skill's report would cover on ``db``, as ``YYYY-MM`` (a quarter as its
    last month), or None. One query, no model: the first SQL section of the skill."""
    from agentic_reporting.data import run_query
    from agentic_reporting.reviews import report_month
    from agentic_reporting.skills import load_skill
    spec = load_skill(ROOT / "skills" / skill).spec.model_dump()
    sec = next(s for s in spec["sections"] if s.get("sql"))
    q = run_query(db, sec["sql"]).to_dict()
    return report_month({"spec": {"sections": [sec]}, "queries": {sec["id"]: q}})


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m finetuning.section_writer.asof",
                                 description=__doc__.splitlines()[0])
    ap.add_argument("--month", required=True, help="YYYY-MM: keep orders up to the end of it")
    ap.add_argument("--out", required=True, help="the copy to write")
    ap.add_argument("--src", default=str(WAREHOUSE), help="the warehouse (default: the sample)")
    args = ap.parse_args(argv)
    db = make_asof_db(args.month, args.out, args.src)
    print(f"wrote {db} (orders up to the end of {args.month})")
    for skill in ("monthly-business-review", "quarterly-business-review"):
        print(f"  {skill} on this copy covers {data_month(skill, db) or '?'} "
              "(a quarter shows as its last month)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
