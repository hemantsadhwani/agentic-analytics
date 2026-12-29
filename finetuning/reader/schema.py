"""The reader's request schema. It lives in the product
(``agentic_reporting.agents.sales_chat.read_request``),
which parses it at serving time; this module re-exports it for the data generator, so the
training label and the request the product checks are one schema."""

from agentic_reporting.agents.sales_chat.read_request import (  # noqa: F401
    ASK_REASONS,
    JSON_SCHEMA,
    REFUSE_REASONS,
    SYSTEM_PROMPT,
    Filter,
    Rank,
    ReadRequest,
    Reason,
    Status,
)
