"""AWS Context drafts an ontology from our table catalogue (docs/plans/2026-12-28-aws-context-trial.md).

    python -m eval.context_trial --document names     # only write the document and show its size
    python -m eval.context_trial --run names          # draft, save the Turtle, delete
    python -m eval.context_trial --run comments

It sends names of tables and columns and four short name lists: no sales rows, no people.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import time
from pathlib import Path

import boto3
import yaml

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "eval" / "results"
CONTRACT = ROOT / "specs" / "sales_tables.yaml"
DB = ROOT / "samples" / "adventureworks.sqlite"
REGION = "eu-west-1"
NOT_SENT = {"dim_customer"}
COLUMNS_NOT_SENT = {"annual_sales"}
MAX_SECONDS = 20 * 60
TAGS = {"project": "agentic"}
PROMPT = (
    "Draft a business ontology for sales reporting from this table catalogue: the business entities and "
    "their parent levels, the relations between them, and the business metrics with how each is "
    "calculated.")
NAME_LISTS = {
    "Product categories": "SELECT DISTINCT EnglishProductCategoryName FROM DimProductCategory",
    "Product subcategories": "SELECT DISTINCT EnglishProductSubcategoryName FROM DimProductSubcategory",
    "Sales territories (region, country, group)":
        "SELECT DISTINCT SalesTerritoryRegion || ', ' || SalesTerritoryCountry || ', ' || "
        "SalesTerritoryGroup FROM DimSalesTerritory WHERE SalesTerritoryRegion <> 'NA'",
    "Promotion types": "SELECT DISTINCT EnglishPromotionType FROM DimPromotion",
}


def _column_line(column: dict, comments: bool) -> str:
    about = f" - {column['about']}" if comments and column.get("about") else ""
    return f"- {column['name']} ({column['type']}){about}"


def _table_part(table: dict, comments: bool) -> str:
    title = f"## Table {table['gold']}"
    about = [table["about"]] if comments and table.get("about") else []
    columns = [column for column in table["columns"] if column["name"] not in COLUMNS_NOT_SENT]
    return "\n".join([title, *about, *(_column_line(column, comments) for column in columns)])


def document(comments: bool) -> str:
    """The catalogue as one page of Markdown: the only thing that leaves for Ireland."""
    contract = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    tables = [table for table in contract["tables"] if table.get("gold") and table["gold"] not in NOT_SENT]
    parts = ["# Table catalogue", *(_table_part(table, comments) for table in tables)]
    with sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True) as con:
        for title, sql in NAME_LISTS.items():
            names = sorted(str(row[0]) for row in con.execute(sql))
            parts.append("\n".join([f"## {title}", *(f"- {name}" for name in names)]))
    return "\n\n".join(parts) + "\n"


def _wait(client, induction_id: str) -> dict:
    """The finished run. A run over the time limit is cancelled."""
    started = time.monotonic()
    while True:
        state = client.get_ontology_induction(ontologyInductionId=induction_id)
        if state["status"] != "INDUCING":
            return state
        if time.monotonic() - started > MAX_SECONDS:
            client.cancel_ontology_induction(ontologyInductionId=induction_id)
            raise SystemExit("cancelled: over the time limit")
        time.sleep(10)


def draft(kind: str) -> dict:
    """Start one draft, save its Turtle, delete it; returns the run's record."""
    client = boto3.client("context", region_name=REGION)
    text = document(comments=kind == "comments")
    started = time.monotonic()
    page = {"name": "catalogue", "contentType": "MARKDOWN", "content": text.encode()}
    induction = client.start_ontology_induction(
        ontologyName=f"aref-trial-{kind}", prompt=PROMPT, tags=TAGS, ontologyTags=TAGS,
        inputConfig={"documents": [page]})
    state = _wait(client, induction["id"])
    record = {"run": kind, "status": state["status"], "seconds": round(time.monotonic() - started),
              "document_bytes": len(text.encode())}
    if state["status"] != "DRAFT":
        client.delete_ontology_induction(ontologyInductionId=induction["id"])
        return {**record, "failure": state.get("failure")}
    ontology = client.get_ontology(ontologyId=state["ontologyId"], sourceFormat="TURTLE")
    (RESULTS / f"context_trial_{kind}.ttl").write_text(ontology["source"], encoding="utf-8")
    client.delete_ontology(ontologyId=state["ontologyId"])
    return {**record, "turtle_bytes": len(ontology["source"]), "issues": ontology.get("validationIssues", [])}


def main() -> None:
    parser = argparse.ArgumentParser(description="AWS Context drafts an ontology from our table catalogue.")
    parser.add_argument("--document", choices=["names", "comments"])
    parser.add_argument("--run", choices=["names", "comments"])
    args = parser.parse_args()
    if args.document:
        text = document(comments=args.document == "comments")
        (RESULTS / f"context_trial_{args.document}.md").write_text(text, encoding="utf-8")
        print(text)
    if args.run:
        record = draft(args.run)
        text = json.dumps(record, indent=1, default=str)
        (RESULTS / f"context_trial_{args.run}.json").write_text(text, encoding="utf-8")
        print(text)


if __name__ == "__main__":
    main()
