"""The typed request the reader returns, and the short prompt the tuned model is trained on.

The model reads words; code does the rest. So the request holds WORDS from the question
(filter phrases, the time phrase) plus names from the ontology (metric, columns). Code
resolves values through the value index and dates through ``timeframe``; it compiles the
SQL. The model never writes SQL or dates.

    {"status": "answer", "reason": null, "metric": "total_sales",
     "group_by": ["DimProduct.EnglishProductName"],
     "filters": [{"column": "DimSalesTerritory.SalesTerritoryRegion", "phrase": "northwest"}],
     "time": "last quarter", "grain": null, "compare": "year_earlier",
     "rank": {"order": "top", "n": 5}}

Every key is always present, in this order, so structured output and the loss see one shape.
The draft here is v1; ADR-0032 fixes it before training (bump ``config.VERSION`` on change).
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

# The JSON schema for structured output (vLLM guided decoding, Bedrock tool use).
JSON_SCHEMA: dict[str, Any] = ReadRequest.model_json_schema()
