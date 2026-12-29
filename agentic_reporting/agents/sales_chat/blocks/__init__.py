"""Typed blocks: what the web console draws for one answer (ADR-0031).

A block is data with a type and fixed fields. The service builds the blocks from the
checked answer; the page draws each one with a registered component. The page never
receives HTML, and never computes a number.

**Every number in a block is a value the answer carried, or code's arithmetic on those
values.** ``Summary``, ``Tile``, ``Bars``, ``Line``, ``Band`` and ``Table`` copy values as
returned. ``Kpis`` and ``Share`` (9 Dec 2026) add the figures a reader looks for first (the
total, the top item and its share, the latest period and its change): Python computes them
from the returned rows, never the model, and each says so (``Kpis.basis``). They are only
built for additive measures (sales, units, counts), never for ratios or percentages.

**Rules pick the chart, never the model.** The shape of the result decides the blocks; the
model's only contribution is the checked text in ``Summary``.

**Investigations (ADR-0035).** ``Plan``, ``Finding`` and ``DataNotes`` copy the answer's
``investigation`` (``agents/investigation/wire.py``) as sent: lines written by code, numbers from rows.
``blocks_from_investigation`` builds the progress snapshot (the plan and the findings so far).

    # the JSON Schema the web types are generated from
    python -m agentic_reporting.agents.sales_chat.blocks --schema
"""

from agentic_reporting.agents.sales_chat.blocks.answer import blocks_from_answer
from agentic_reporting.agents.sales_chat.blocks.cells import human
from agentic_reporting.agents.sales_chat.blocks.contract import (
    BASIS,
    MAX_BARS,
    AnswerState,
    Band,
    Bars,
    DataNotes,
    Finding,
    Kpis,
    Line,
    Notice,
    Plan,
    Question,
    Share,
    Sources,
    Summary,
    Table,
    Tile,
    Working,
    schema,
)
from agentic_reporting.agents.sales_chat.blocks.figures import additive, partial_periods, period_end
from agentic_reporting.agents.sales_chat.blocks.investigation import blocks_from_investigation

__all__ = [
    "AnswerState", "BASIS", "Band", "Bars", "DataNotes", "Finding", "Kpis", "Line", "MAX_BARS", "Notice",
    "Plan", "Question", "Share", "Sources", "Summary", "Table", "Tile", "Working", "additive",
    "blocks_from_answer", "blocks_from_investigation", "human", "partial_periods", "period_end",
    "schema",
]
