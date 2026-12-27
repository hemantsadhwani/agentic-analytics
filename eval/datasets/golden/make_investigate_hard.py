"""Write the harder cases for the investigation eval (``eval/investigate_eval.py``, ADR-0035).

    python -m eval.datasets.golden.make_investigate_hard            # needs samples/adventureworks.sqlite
    python -m eval.datasets.golden.make_investigate_hard --check    # exit 1 if the file differs
    python -m eval.datasets.golden.make_investigate_hard --search   # run the search again (about 20 s)

**Why a second set.** On the first set (``make_investigate_golden.py``) the fixed plan was right
as often as the planner, so that set cannot say what the planner is for. A harder case is one
the fixed plan cannot answer in full: the part that holds at least half of the change sits in a
split the fixed plan never runs (``OFF_PLAN``: product model, country, region, colour). The
fixed plan runs only the standard splits (``skills/investigate-a-change/agents.yaml``).

**Found by rule, not by hand** (27 Dec 2026, before any run on a model). ``search`` reads every
month and quarter pair of four metrics in twelve scopes and keeps a pair when:

* both channels have data on every day of both periods (no data note to explain);
* the total moved by at least ``MIN_CHANGE``, and by no more than ``MAX_CHANGE``;
* the largest mover of an off-plan split, in the direction of the change, holds between
  ``base.MIN_SHARE`` and ``MAX_SHARE`` of it, and leads the next one by ``MIN_LEAD``;
* that member is not a member of a standard split under another name (same name or same rows:
  Australia is the whole Pacific group), and a region is not a country (Germany is both).

``pick`` then takes four cases per split in a fixed order, the clearest first, with no period
pair, member, metric or scope repeated too often. Region gave two, so the set has 14 cases:
x01 to x07 = ``dev_hard`` (may be used while building), y01 to y07 = ``heldout_hard`` (run once,
last, never tuned on). The 14 below are the search's output, frozen; ``--search`` proves it.

Reference numbers come from the first builder's reference SQL (``base.build_case``), never
from the code under test. ``build`` refuses a case that breaks a rule above.
"""

from __future__ import annotations

import argparse
import calendar
import json
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from eval.datasets.golden import make_investigate_golden as base

OUT = Path(__file__).resolve().parent / "investigate_hard_questions_adventureworks.json"

MIN_CHANGE, MAX_CHANGE = 0.10, 3.0     # the total moved by 10% to 300%
MAX_SHARE = 1.2                         # above this the parts offset each other: another kind of case
MIN_LEAD = 0.25                         # the top mover leads the next by 25 points of the change
PER_SPLIT = 4                           # cases wanted per off-plan split

# Splits the fixed plan never runs, in the order ``pick`` reads them. Country is in the first
# builder's own list already; the other three are added while this builder runs (``more_dims``).
OFF_PLAN = ["sales territory country", "sales territory region", "product model", "colour"]
EXTRA_DIM = {"sales territory region": "DimSalesTerritory.SalesTerritoryRegion",
             "product model": "DimProduct.ModelName", "colour": "DimProduct.Color"}
STANDARD = ["channel", "product category", "sales territory group", "product subcategory",
            "promotion type"]
COUNTRIES = {"Australia", "Canada", "France", "Germany", "United Kingdom", "United States"}
NO_NAME = {"(none)", "NA"}

# metric -> (measure in the search's table, the one channel it covers)
METRICS = {"total_sales": ("sales", None), "total_units": ("units", None),
           "internet_sales": ("sales", "Internet"), "reseller_sales": ("sales", "Reseller")}
PHRASE = {"total_sales": "total sales", "total_units": "total units",
          "internet_sales": "internet sales", "reseller_sales": "reseller sales"}
SCOPES: list[dict[str, str]] = [
    {}, *[{"product category": c} for c in ("Bikes", "Components", "Clothing", "Accessories")],
    *[{"sales territory group": t} for t in ("North America", "Europe", "Pacific")],
    *[{"product category": c, "sales territory group": t}
      for c in ("Bikes", "Components") for t in ("North America", "Europe")]]
# Both channels have data on every day from January 2011 to October 2013.
MONTHS = [f"{y}-{m:02d}" for y in (2011, 2012, 2013) for m in range(1, 13)][:34]
QUARTERS = [f"{y}-Q{q}" for y in (2011, 2012, 2013) for q in range(1, 5)][:11]

ABOUT = ("Harder cases for eval/investigate_eval.py (ADR-0035): the part that holds most of the "
         "change sits in a split the fixed plan never runs. Found by the search in "
         "eval/datasets/golden/make_investigate_hard.py on 27 Dec 2026, by rules fixed before "
         "any run on a model; reference numbers by the first builder's reference SQL, never by "
         "the code under test. split: dev_hard = may be used while building; heldout_hard = run "
         "once at the end, never tuned on.")


def _case(cid: str, question: str, scope: tuple[str, dict[str, str]], periods: tuple[str, str],
          driver: tuple[str, str]) -> dict[str, Any]:
    """One case: ``scope`` = (metric, filters), ``driver`` = (off-plan split, its member)."""
    return {"id": cid, "split": "dev_hard" if cid.startswith("x") else "heldout_hard",
            "question": question, "expected_status": "answered", "metric": scope[0],
            "filters": scope[1], "period_a": periods[0], "period_b": periods[1],
            "intent": {"completeness": False,
                       "must_name": [{"dimension": driver[0], "member": driver[1]}]}}


_BIKES, _EUROPE = {"product category": "Bikes"}, {"sales territory group": "Europe"}
_NORTH, _PACIFIC = {"sales territory group": "North America"}, {"sales territory group": "Pacific"}

CASES: list[dict[str, Any]] = [
    _case("x01", "Why did Bikes sales in Europe fall in June 2012?",
          ("total_sales", {**_BIKES, **_EUROPE}), ("2012-05", "2012-06"),
          ("sales territory country", "United Kingdom")),
    _case("y01", "Why did Bikes sales fall in August 2012?", ("total_sales", _BIKES),
          ("2012-07", "2012-08"), ("sales territory country", "United States")),
    _case("x02", "Why did internet sales in Europe grow in November 2011?",
          ("internet_sales", _EUROPE), ("2011-10", "2011-11"),
          ("sales territory country", "France")),
    _case("y02", "Why did reseller sales in Europe grow in December 2012?",
          ("reseller_sales", _EUROPE), ("2012-11", "2012-12"),
          ("sales territory country", "Germany")),
    _case("x03", "Why did internet sales in North America grow in March 2011?",
          ("internet_sales", _NORTH), ("2011-02", "2011-03"),
          ("sales territory region", "Southwest")),
    _case("y03", "Why did reseller sales of Components in North America fall in November 2012?",
          ("reseller_sales", {"product category": "Components", **_NORTH}),
          ("2012-10", "2012-11"), ("sales territory region", "Northwest")),
    _case("x04", "Why did internet sales in Europe grow in August 2011?",
          ("internet_sales", _EUROPE), ("2011-07", "2011-08"), ("product model", "Road-150")),
    _case("y04", "Why did internet sales in North America fall in March 2012?",
          ("internet_sales", _NORTH), ("2012-02", "2012-03"), ("product model", "Road-250")),
    _case("x05", "Why did total sales in Europe fall in August 2013?", ("total_sales", _EUROPE),
          ("2013-07", "2013-08"), ("product model", "Touring-1000")),
    _case("y05", "Why did reseller sales of Components in North America grow in February 2013?",
          ("reseller_sales", {"product category": "Components", **_NORTH}),
          ("2013-01", "2013-02"), ("product model", "HL Touring Frame")),
    _case("x06", "Why did internet sales in North America grow in December 2011?",
          ("internet_sales", _NORTH), ("2011-11", "2011-12"), ("colour", "Red")),
    _case("y06", "Why did total units of Bikes in Europe fall in May 2013?",
          ("total_units", {**_BIKES, **_EUROPE}), ("2013-04", "2013-05"), ("colour", "Blue")),
    _case("x07", "Why did internet sales fall in July 2012?", ("internet_sales", {}),
          ("2012-06", "2012-07"), ("colour", "Black")),
    _case("y07", "Why did reseller sales in the Pacific grow in July 2013?",
          ("reseller_sales", _PACIFIC), ("2013-06", "2013-07"), ("colour", "Yellow")),
]


@contextmanager
def more_dims() -> Iterator[None]:
    """The first builder's dimension list with the off-plan splits added, for this builder only
    (the first set's file stays byte for byte what it was)."""
    before = dict(base.DIM)
    base.DIM.update(EXTRA_DIM)
    try:
        yield
    finally:
        base.DIM.clear()
        base.DIM.update(before)


# --- the frozen cases ----------------------------------------------------------------------------

def _refuse(cid: str, why: str) -> None:
    raise SystemExit(f"{cid}: {why}; not a harder case, fix it before freezing")


def check_hard(conn: sqlite3.Connection, case: dict[str, Any], built: dict[str, Any]) -> None:
    """Refuse a case that breaks a rule of this set (the rules in the module's docstring)."""
    ref, cid = built["reference"], case["id"]
    if ref["gaps"]:
        _refuse(cid, "a source has days with no data")
    if not MIN_CHANGE * 100 <= abs(ref["change_pct"]) <= MAX_CHANGE * 100:
        _refuse(cid, f"the total moved {ref['change_pct']}%")
    scope = base.Scope(case["metric"], case["filters"])
    a, b = ref["period_a"], ref["period_b"]
    movers = base._movers(conn, scope, a, b, ref["change"])
    standard = [r for d in STANDARD if d in movers for r in movers[d]]
    for m in ref["must_name"]:
        if m["dimension"] not in OFF_PLAN:
            _refuse(cid, f"{m['dimension']} is a split the fixed plan runs")
        same_way = [r for r in movers[m["dimension"]] if r["change"] * ref["change"] > 0]
        lead = m["share_pct"] - (same_way[1]["share_pct"] if len(same_way) > 1 else 0.0)
        if m["share_pct"] > MAX_SHARE * 100 or lead < MIN_LEAD * 100:
            _refuse(cid, f"{m['member']} holds {m['share_pct']}%, {lead:.1f} points ahead")
        if any(r["member"] == m["member"] or (r["a"], r["b"]) == (m["a"], m["b"])
               for r in standard):
            _refuse(cid, f"{m['member']} is a member of a standard split")


def build(db: Path = base.DB) -> dict[str, Any]:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        with more_dims():
            cases = [base.build_case(conn, c) for c in CASES]
            for case, built in zip(CASES, cases, strict=True):
                check_hard(conn, case, built)
    finally:
        conn.close()
    rules = {"off_plan": OFF_PLAN, "standard": STANDARD,
             "total_change": f"{MIN_CHANGE:.0%} to {MAX_CHANGE:.0%}, no data gap in either period",
             "must_name": f"the largest mover of an off-plan split, {base.MIN_SHARE:.0%} to "
                          f"{MAX_SHARE:.0%} of the change, {MIN_LEAD:.0%} ahead of the next, "
                          "and not a member of a standard split"}
    return {"about": ABOUT, "rules": rules, "cases": cases}


# --- the search (one read of the warehouse, then plain Python) ------------------------------------

def _quarter(month: str) -> str:
    return f"{month[:4]}-Q{(int(month[5:]) - 1) // 3 + 1}"


def cube(conn: sqlite3.Connection) -> list[tuple[str, dict[str, str], float, float]]:
    """``(month, {dimension: member}, sales, units)`` for every combination in FactSales."""
    dims = list(base.DIM)
    cols = ", ".join(base._col("FactSales", d) for d in dims)
    sql = (f"SELECT substr(FactSales.OrderDate, 1, 7), {cols}, SUM(FactSales.SalesAmount), "
           f"SUM(FactSales.OrderQuantity) FROM FactSales {base._joins('FactSales')} "
           f"GROUP BY 1, {', '.join(str(i + 2) for i in range(len(dims)))}")
    return [(r[0], {d: "(none)" if v is None else str(v) for d, v in zip(dims, r[1:-2], strict=True)},
             float(r[-2] or 0.0), float(r[-1] or 0.0)) for r in conn.execute(sql)]


def _tables(rows: list[tuple[str, dict[str, str], float, float]], measure: str, quarterly: bool
            ) -> tuple[dict[str, float], dict[str, dict[str, dict[str, float]]]]:
    """The total per period, and per dimension each member's value per period."""
    total: dict[str, float] = {}
    tabs: dict[str, dict[str, dict[str, float]]] = {d: {} for d in base.DIM}
    for month, parts, sales, units in rows:
        p = _quarter(month) if quarterly else month
        v = sales if measure == "sales" else units
        total[p] = total.get(p, 0.0) + v
        for d, member in parts.items():
            cell = tabs[d].setdefault(member, {})
            cell[p] = cell.get(p, 0.0) + v
    return total, tabs


def _top(tab: dict[str, dict[str, float]], pair: tuple[str, str], change: float
         ) -> tuple[str, float, float, float, float] | None:
    """An off-plan split's largest mover with the change: ``(name, a, b, share, next share)``."""
    rows = [(m, v.get(pair[0], 0.0), v.get(pair[1], 0.0)) for m, v in tab.items()]
    same = sorted((r for r in rows if (r[2] - r[1]) * change > 0), key=lambda r: -abs(r[2] - r[1]))
    if not same or sum(1 for r in rows if r[1] or r[2]) < 3:
        return None
    name, a, b = same[0]
    nxt = (same[1][2] - same[1][1]) / change if len(same) > 1 else 0.0
    return name, a, b, round((b - a) / change, 3), round(nxt, 3)


def _pair_candidates(total: dict[str, float], tabs: dict[str, dict[str, dict[str, float]]],
                     standard: list[str], pair: tuple[str, str]) -> list[dict[str, Any]]:
    ta, tb = total.get(pair[0], 0.0), total.get(pair[1], 0.0)
    change = tb - ta
    if abs(ta) < 1000 or not MIN_CHANGE <= abs(change) / abs(ta) <= MAX_CHANGE:
        return []
    names = {m for d in standard for m in tabs[d]}
    values = {(round(v.get(pair[0], 0.0), 2), round(v.get(pair[1], 0.0), 2))
              for d in standard for v in tabs[d].values()}
    out = []
    for d in OFF_PLAN:
        top = _top(tabs[d], pair, change)
        if top is None:
            continue
        name, a, b, share, nxt = top
        if name in NO_NAME | names or (round(a, 2), round(b, 2)) in values:
            continue
        if d == "sales territory region" and name in COUNTRIES:
            continue
        if base.MIN_SHARE <= share <= MAX_SHARE and share - nxt >= MIN_LEAD:
            out.append({"a": pair[0], "b": pair[1], "dim": d, "member": name, "share": share,
                        "next": nxt, "up": change > 0})
    return out


def search(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Every candidate: a metric, a scope and two periods next to each other that pass the rules."""
    with more_dims():
        rows = cube(conn)
        out = []
        for metric, (measure, channel) in METRICS.items():
            for filters in SCOPES:
                mine = [r for r in rows if (channel is None or r[1]["channel"] == channel)
                        and all(r[1][k] == v for k, v in filters.items())]
                standard = [d for d in STANDARD if d not in filters
                            and not (d == "channel" and channel)]
                for quarterly, periods in ((False, MONTHS), (True, QUARTERS)):
                    total, tabs = _tables(mine, measure, quarterly)
                    for pair in zip(periods, periods[1:], strict=False):
                        out += [{"metric": metric, "filters": filters, **c}
                                for c in _pair_candidates(total, tabs, standard, pair)]
    return out


def pick(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Up to ``PER_SPLIT`` per off-plan split, clearest first: a period pair once in the set; in
    one split a member once, a metric twice, a scope twice."""
    picked: list[dict[str, Any]] = []
    for dim in OFF_PLAN:
        pool = sorted((c for c in candidates if c["dim"] == dim),
                      key=lambda c: (-(c["share"] - c["next"]), c["metric"], c["a"]))
        seen: dict[str, int] = {}
        mine = 0
        for c in pool:
            scope = json.dumps(c["filters"], sort_keys=True)
            if (c["a"], c["b"]) in {(p["a"], p["b"]) for p in picked}:
                continue
            if seen.get(c["member"], 0) >= 1 or seen.get(c["metric"], 0) >= 2 or seen.get(
                    scope, 0) >= 2:
                continue
            for k in (c["member"], c["metric"], scope):
                seen[k] = seen.get(k, 0) + 1
            picked.append(c)
            mine += 1
            if mine == PER_SPLIT:
                break
    return picked


def question(c: dict[str, Any]) -> str:
    """The one wording rule: metric, scope, direction, the later period."""
    category, group = c["filters"].get("product category"), c["filters"].get("sales territory group")
    subject = (f"{category} sales" if c["metric"] == "total_sales" and category
               else PHRASE[c["metric"]] + (f" of {category}" if category else ""))
    where = f" in {'the Pacific' if group == 'Pacific' else group}" if group else ""
    year, month = c["b"].split("-")
    return (f"Why did {subject}{where} {'grow' if c['up'] else 'fall'} in "
            f"{calendar.month_name[int(month)]} {year}?")


def searched_cases(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """The search's picks as cases, numbered as ``CASES`` is (x = even picks, y = odd)."""
    out = []
    for i, c in enumerate(pick(search(conn))):
        cid = f"{'xy'[i % 2]}{i // 2 + 1:02d}"
        out.append(_case(cid, question(c), (c["metric"], c["filters"]), (c["a"], c["b"]),
                         (c["dim"], c["member"])))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="exit 1 if the file differs")
    ap.add_argument("--search", action="store_true", help="exit 1 if the search picks other cases")
    args = ap.parse_args(argv)
    if not base.DB.is_file():
        print(f"missing {base.DB}: python samples/load_adventureworks.py")
        return 1
    if args.search:
        conn = sqlite3.connect(f"file:{base.DB}?mode=ro", uri=True)
        same = searched_cases(conn) == CASES
        conn.close()
        print("harder cases: the search picks the frozen 14" if same else "harder cases: DIFFER")
        return 0 if same else 1
    text = base.text_of(build())
    if args.check:
        same = OUT.is_file() and OUT.read_text(encoding="utf-8") == text
        print("investigate hard: up to date" if same else "investigate hard: DIFFERS")
        return 0 if same else 1
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {OUT.relative_to(base.ROOT)} ({len(CASES)} cases)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
