"""The typed request the question reader returns (ADR-0032), and the prompt it is trained on.

The model reads words; code does the rest. So the request holds WORDS from the question
(filter phrases, the time phrase) plus names from the ontology (metric, columns). Code
resolves values through the value index and dates through ``timeframe``; it compiles the
SQL (``sql_compile``). The model never writes SQL or dates.

    {"status": "answer", "reason": null, "metric": "total_sales",
     "group_by": ["DimProduct.EnglishProductName"],
     "filters": [{"column": "DimSalesTerritory.SalesTerritoryRegion", "phrase": "northwest"}],
     "time": "last quarter", "grain": null, "compare": "year_earlier",
     "rank": {"order": "top", "n": 5}}

Every key is always present, in this order, so structured output and the loss see one shape.
It lives in the product package because the product parses it at serving time; the
fine-tuning data generator (``finetuning.reader``) imports it from here, so the label the
model is trained on and the request the product checks are one schema. Bump
``finetuning.reader.config.VERSION`` on any change.
"""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Status = Literal["answer", "ask_back", "refuse"]
Reason = Literal["no_metric", "ambiguous_metric",                 # ask_back
                 "out_of_scope", "unknown_metric", "personal_data", "write_request"]  # refuse
ASK_REASONS = {"no_metric", "ambiguous_metric"}
REFUSE_REASONS = {"out_of_scope", "unknown_metric", "personal_data", "write_request"}


class Filter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    column: str
    phrase: str


class Rank(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order: Literal["top", "bottom"]
    n: int = Field(ge=1, le=100)


class ReadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Status
    reason: Reason | None = None
    metric: str | None = None
    group_by: list[str] = Field(default_factory=list)
    filters: list[Filter] = Field(default_factory=list)
    time: str | None = None
    grain: Literal["year", "quarter", "month", "week", "day"] | None = None
    compare: Literal["year_earlier", "previous_period"] | None = None
    rank: Rank | None = None

    @model_validator(mode="after")
    def _consistent(self) -> ReadRequest:
        if self.status == "answer" and (self.metric is None or self.reason is not None):
            raise ValueError("an answer needs a metric and no reason")
        if self.status == "ask_back" and self.reason not in ASK_REASONS:
            raise ValueError("ask_back needs no_metric or ambiguous_metric")
        if self.status == "refuse":
            if self.reason not in REFUSE_REASONS:
                raise ValueError("refuse needs a refuse reason")
            if self.metric or self.group_by or self.filters or self.time or self.rank:
                raise ValueError("a refusal carries no reading")
        if self.compare and not self.time:
            raise ValueError("a comparison needs the period it starts from")
        if self.rank and not self.group_by:
            raise ValueError("a ranking needs something to rank")
        return self

    def to_json(self) -> str:
        """The assistant's reply: compact, every key, fixed order."""
        return json.dumps(self.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":"))


SYSTEM_PROMPT = (
    "Read the sales question into one JSON request for the AdventureWorks analytics service. "
    "Use governed metric names and table.column names only. Copy filter and time words from the "
    "question, in lower case. If no metric is named or it is ambiguous, ask back; if the question is outside "
    "sales data, asks for personal data or asks to change data, refuse."
)

# Every governed metric and table.column name, in compact form. The tuned reader (ADR-0032) is
# trained and served with this text after SYSTEM_PROMPT, so it reads names instead of memorising
# them. tests/finetuning/test_reader_arms.py fails if it drifts from specs/ (via the bench prompt).
NAMES_BLOCK = (
    '\n'
    '\n'
    'METRICS: total_sales, total_orders, total_units, total_gross_margin, gross_margin_pct, '
    'internet_sales, internet_orders, internet_units, internet_gross_margin, '
    'reseller_sales, reseller_orders, reseller_units, reseller_gross_margin\n'
    'COLUMNS:\n'
    '- DimProduct.EnglishProductName: product\n'
    '- DimProduct.ModelName: product model\n'
    '- DimProductSubcategory.EnglishProductSubcategoryName: product subcategory\n'
    '- DimProductCategory.EnglishProductCategoryName: product category\n'
    '- DimProduct.Color: colour\n'
    '- DimSalesTerritory.SalesTerritoryRegion: sales territory region\n'
    '- DimSalesTerritory.SalesTerritoryCountry: sales territory country\n'
    '- DimSalesTerritory.SalesTerritoryGroup: sales territory group\n'
    '- DimGeography.StateProvinceName: state or province (of the customer or reseller)\n'
    '- DimReseller.ResellerName: reseller\n'
    '- DimReseller.BusinessType: reseller business type\n'
    '- DimPromotion.EnglishPromotionName: promotion\n'
    '- orders.region: region\n'
    '- products.category: product category\n'
    '- customers.segment: customer segment'
)
READER_PROMPT = SYSTEM_PROMPT + NAMES_BLOCK

# The JSON schema for structured output (vLLM guided decoding, Bedrock tool use).
JSON_SCHEMA: dict[str, Any] = ReadRequest.model_json_schema()
