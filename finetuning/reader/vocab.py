"""The vocabulary the generator draws from: governed names from specs/, values from the warehouse.

* Metrics: the AdventureWorks metrics in ``specs/metrics.yaml`` (tables starting ``Fact``).
  Their words are the spec's label and synonyms plus PLAIN_METRIC_WORDS: everyday words that
  are NOT in the spec. Those plain words are the point of the reader (retrieval misses them).
* Columns: the entity columns in ``specs/entities.yaml`` that exist in the warehouse, with
  their words in DIMENSION_WORDS.
* Values: distinct values of each column. A value listed under two columns belongs to the
  column listed first, as in the value index (``values.py``).
* Reachable: a column may be used with a metric only if its table is reachable from the
  metric's table by following foreign keys (or the joins declared for a view), many side to
  one side, as the schema graph does.

A word or value marked held out never appears in train; ``val_heldout`` uses them to measure
whether the model reads words it was never shown.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from finetuning.reader import config

# Everyday words for each metric that are NOT synonyms in specs/metrics.yaml.
# (train words, held-out words). Held-out words never appear in train.
PLAIN_METRIC_WORDS: dict[str, tuple[list[str], list[str]]] = {
    "total_sales": (["sales value", "dollar sales", "sales dollars", "amount sold", "sales total"],
                    ["takings", "money taken"]),
    "total_orders": (["order numbers", "order tally", "count of orders", "orders booked"],
                     ["purchase orders placed"]),
    "total_units": (["unit volume", "units shipped", "pieces sold", "volume sold"],
                    ["number of items sold"]),
    "total_gross_margin": (["margin dollars", "gross margin dollars", "profit dollars", "dollar margin"],
                           ["earnings after product cost"]),
    "gross_margin_pct": (["margin %", "gross margin rate", "profitability %", "percent margin"],
                         ["margin as a share of sales"]),
    "internet_sales": (["website sales", "e-commerce sales", "sales on the website", "direct online sales"],
                       ["sales through the web shop"]),
    "internet_orders": (["website orders", "e-commerce orders", "orders on the website"],
                        ["web shop orders"]),
    "internet_units": (["units sold on the website", "e-commerce units", "website units"],
                       ["items sold through the web shop"]),
    "internet_gross_margin": (["website margin", "e-commerce margin", "e-commerce profit"],
                              ["web shop profit"]),
    "reseller_sales": (["sales through resellers", "partner sales", "b2b sales", "sales via dealers"],
                       ["trade sales"]),
    "reseller_orders": (["orders from resellers", "partner orders", "b2b orders"],
                        ["trade orders"]),
    "reseller_units": (["units sold through resellers", "partner units", "b2b units"],
                       ["trade units"]),
    "reseller_gross_margin": (["partner margin", "b2b margin", "margin from resellers"],
                              ["trade margin"]),
}

# Words for each entity column: (singular, plural) pairs; the last pair of each is held out.
DIMENSION_WORDS: dict[str, list[tuple[str, str]]] = {
    "DimProduct.EnglishProductName": [("product", "products"), ("item", "items"), ("sku", "skus"),
                                      ("product name", "product names")],
    "DimProduct.ModelName": [("product model", "product models"), ("model", "models"),
                             ("bike model", "bike models")],
    "DimProductSubcategory.EnglishProductSubcategoryName": [("subcategory", "subcategories"),
                                                            ("product subcategory", "product subcategories"),
                                                            ("sub-category", "sub-categories"),
                                                            ("product type", "product types")],
    "DimProductCategory.EnglishProductCategoryName": [("category", "categories"),
                                                      ("product category", "product categories"),
                                                      ("product family", "product families")],
    "DimProduct.Color": [("colour", "colours"), ("color", "colors"), ("product colour", "product colours")],
    "DimSalesTerritory.SalesTerritoryRegion": [("region", "regions"), ("sales region", "sales regions"),
                                               ("territory", "territories"), ("sales area", "sales areas")],
    "DimSalesTerritory.SalesTerritoryCountry": [("country", "countries"), ("market", "markets"),
                                                ("sales country", "sales countries")],
    "DimSalesTerritory.SalesTerritoryGroup": [("territory group", "territory groups"),
                                              ("continent", "continents"), ("geo", "geos")],
    "DimGeography.StateProvinceName": [("state", "states"), ("province", "provinces"),
                                       ("state or province", "states or provinces")],
    "DimReseller.ResellerName": [("reseller", "resellers"), ("dealer", "dealers"), ("store", "stores"),
                                 ("shop", "shops")],
    "DimReseller.BusinessType": [("business type", "business types"), ("reseller type", "reseller types"),
                                 ("kind of reseller", "kinds of reseller")],
    "DimPromotion.EnglishPromotionName": [("promotion", "promotions"), ("promo", "promos"),
                                          ("discount", "discounts"), ("offer", "offers")],
}

SKIP_VALUES = {"NA", "N/A", ""}


def _held(text: str) -> bool:
    h = int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:8], 16) / 0xFFFFFFFF
    return h < config.HELDOUT_VALUE_SHARE


@dataclass
class Metric:
    name: str
    table: str
    label: str
    words: list[str]           # train words (label + spec synonyms + plain train words)
    heldout_words: list[str]   # plain held-out words


@dataclass
class Column:
    name: str                  # table.column
    table: str
    words: list[tuple[str, str]]
    heldout_words: list[tuple[str, str]]
    values: list[str] = field(default_factory=list)
    heldout_values: list[str] = field(default_factory=list)


@dataclass
class Vocab:
    metrics: dict[str, Metric]
    columns: dict[str, Column]
    reachable: dict[str, set[str]]     # metric table -> tables it reaches
    all_values: dict[str, set[str]]    # column -> every value, lowercased (for checks)

    def columns_for(self, metric: str) -> list[Column]:
        tables = self.reachable[self.metrics[metric].table]
        return [c for c in self.columns.values() if c.table in tables]


def _reachable(conn: sqlite3.Connection, start: str, declared: dict[str, list[str]]) -> set[str]:
    seen, todo = {start}, deque([start])
    while todo:
        t = todo.popleft()
        nxt = [r[2] for r in conn.execute(f'PRAGMA foreign_key_list("{t}")')] + declared.get(t, [])
        for n in nxt:
            if n not in seen:
                seen.add(n)
                todo.append(n)
    return seen


def _load_metrics(mdoc: dict, tables: set[str]) -> dict[str, Metric]:
    """The governed metrics on a fact table, each with its words; a word naming two metrics is
    ambiguous and kept out of answers (ask_back uses it)."""
    metrics: dict[str, Metric] = {}
    for m in mdoc["metrics"]:
        if not str(m.get("table", "")).startswith("Fact") or m["table"] not in tables:
            continue
        train_plain, held_plain = PLAIN_METRIC_WORDS.get(m["name"], ([], []))
        words = [m["label"].split(" (")[0].lower(), *[s.lower() for s in m.get("synonyms", []) or []],
                 *train_plain]
        metrics[m["name"]] = Metric(m["name"], m["table"], m["label"], list(dict.fromkeys(words)), held_plain)

    owners: dict[str, set[str]] = {}
    for m in metrics.values():
        for w in m.words + m.heldout_words:
            owners.setdefault(w, set()).add(m.name)
    for m in metrics.values():
        m.words = [w for w in m.words if len(owners[w]) == 1]
        m.heldout_words = [w for w in m.heldout_words if len(owners[w]) == 1]
    return metrics


def _declared_joins(mdoc: dict) -> dict[str, list[str]]:
    """Dataset name -> the tables its declared joins reach."""
    declared: dict[str, list[str]] = {}
    for d in mdoc.get("datasets", []) or []:
        declared[d["name"]] = [right.split(".", 1)[0] for _, right in d.get("joins", [])]
    return declared


def _column_values(conn: sqlite3.Connection, table: str, column: str) -> list[str]:
    """The column's distinct values, trimmed, without the skipped ones."""
    sql = f'SELECT DISTINCT "{column}" FROM "{table}" WHERE "{column}" IS NOT NULL ORDER BY 1'
    vals = [r[0] for r in conn.execute(sql)]
    return [str(v).strip() for v in vals if str(v).strip() not in SKIP_VALUES]


def _load_columns(conn: sqlite3.Connection, edoc: dict,
                  tables: set[str]) -> tuple[dict[str, Column], dict[str, set[str]]]:
    """(entity columns with their words and values, every value of each column lowercased)."""
    columns: dict[str, Column] = {}
    owner_of_value: dict[str, str] = {}
    all_values: dict[str, set[str]] = {}
    for e in edoc["entities"]:
        col = e.get("column")
        if not col or col not in DIMENSION_WORDS:
            continue
        t, c = col.split(".", 1)
        if t not in tables:
            continue
        vals = _column_values(conn, t, c)
        all_values[col] = {v.lower() for v in vals}
        mine = []
        for v in vals:                                  # first-listed column owns a shared value
            if v.lower() not in owner_of_value:
                owner_of_value[v.lower()] = col
                mine.append(v)
        words = DIMENSION_WORDS[col]
        held = [v for v in mine if _held(v)] if len(mine) >= config.HELDOUT_MIN_POOL else []
        columns[col] = Column(col, t, words[:-1], words[-1:], [v for v in mine if v not in held], held)
    return columns, all_values


def load(db: Path = config.WAREHOUSE) -> Vocab:
    specs = config.ROOT / "specs"
    mdoc = yaml.safe_load((specs / "metrics.yaml").read_text(encoding="utf-8"))
    edoc = yaml.safe_load((specs / "entities.yaml").read_text(encoding="utf-8"))
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
    metrics = _load_metrics(mdoc, tables)
    declared = _declared_joins(mdoc)
    columns, all_values = _load_columns(conn, edoc, tables)
    reachable = {m.table: _reachable(conn, m.table, declared) for m in metrics.values()}
    conn.close()
    return Vocab(metrics, columns, reachable, all_values)
