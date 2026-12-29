"""The analytics chatbot: a question → a checked answer, its SQL, and what it assumed.

    python -m agentic_reporting.agents.sales_chat.chat --db samples/adventureworks.sqlite \\
        "What were internet sales of Mountain-200 Black, 38 in the Northwest in the last 10 days?"
    python -m agentic_reporting.agents.sales_chat.chat --db samples/adventureworks.sqlite
        --provider bedrock-converse "..."
    python -m agentic_reporting.agents.sales_chat.chat ...
        --metric internet_sales "Sales in Canada last month"

The same governed path as a scheduled report, one question at a time:

1. **Understand, in code (no LLM).** The value index turns names into exact filters
   ("Northwest" → ``DimSalesTerritory.SalesTerritoryRegion = 'Northwest'``). Time words become
   exact dates, anchored on the latest date in the data. Schema linking picks the governed
   metric, the tables and the join path (fact → dimension only).
   A plain "sales" or "profit" means the company total (the ``FactSales`` view, both
   channels); "internet sales" means one channel. A metric read from a view of several
   sources is anchored on the date ALL sources have reached ("complete through"), so a
   combined number never silently stops being combined.
2. **Ask back instead of guessing.** A word that names two metrics ("margin": dollars or
   percent?) returns a clarifying question with options. So does "this quarter and last
   year" (the same dates last year, or the whole year?). Any content word that matched
   nothing ("Atlas Laptop") stops the run with the closest known values: a dropped word is a
   dropped filter, and a dropped filter answers a bigger question than the one asked.
   A table that can only be reached by going back from a dimension to a fact (internet sales
   "by reseller") is refused: that join repeats rows and inflates the sum.
3. **Write SQL from the linked subset only** (``sql_writer``): one model call, guarded, the
   resolved filters and dates checked to be in the SQL (one repair), read-only execution over
   the linked tables, 200-row cap.
4. **Answer, checked.** A one-row result is answered from a template (no model call: cheaper,
   and it cannot misstate the number). A larger result is summarised by the model in the
   report's ``{text, numbers_used}`` envelope and run through the same deterministic
   checker; one repair, then the template is used instead.
5. **Two periods** ("this quarter vs last year"; ``compare``, ADR-0015). The model writes one
   query, for the first period. Code swaps its two date literals for the second period,
   runs it through the same guarded path, aligns the rows by label and does the subtraction.
6. **Show the work.** Every answer carries its SQL, the metric definition and owner, the date
   range, the filters, the data's last date, the check result, tokens and cost; each is
   appended to a hash-chained audit log.
7. **Forecast questions** ("what demand do we expect next quarter?") never reach the SQL
   route. They go to ``forecast_chat`` (ADR-0018): a model picks a forecast MCP tool and its
   arguments, code checks the pick, the tool's table is answered like a SQL result.
8. **Graph questions** ("which product models are in the Clothing category?") name no metric:
   they go to ``graph_chat`` (ADR-0030), governed text-to-Cypher over the knowledge graph in
   Neptune. A question the graph route refuses falls through to the documents.

Exit codes: 0 answered · 2 clarify / not understood · 3 refused · 4 provider unavailable ·
5 limited (a per-user rate or daily limit; only with ``--user``, see ``session``).

With ``--user`` (or ``$REPORT_USER``) the question goes through ``session.ask_as``: a thread,
saved terms, follow-ups and a default scope, each shown as a rewrite of the question
(ADR-0021, ADR-0022). Without it the CLI is stateless, one question at a time.
"""

from agentic_reporting.agents.sales_chat.chat.answer import ChatAnswer, Status
from agentic_reporting.agents.sales_chat.chat.cli import EXIT, main
from agentic_reporting.agents.sales_chat.chat.code_sentences import (
    group_answer,
    series_answer,
    template_answer,
    with_separators,
)
from agentic_reporting.agents.sales_chat.chat.database import (
    completeness_notes,
    knowledge,
    last_dates,
)
from agentic_reporting.agents.sales_chat.chat.documents import entity_terms
from agentic_reporting.agents.sales_chat.chat.pipeline import ask
from agentic_reporting.agents.sales_chat.chat.printing import render
from agentic_reporting.agents.sales_chat.chat.request import Asked, AskOptions, Warehouse
from agentic_reporting.agents.sales_chat.chat.wiring import (
    documents_for,
    forecasts_for,
    get_providers,
    golden_sql,
)
from agentic_reporting.agents.sales_chat.chat.words import _time_words, _without_spans, not_understood
from agentic_reporting.agents.sales_chat.chat_audit import _Audit
from agentic_reporting.data.documents import Documents

__all__ = [
    "AskOptions", "Asked", "ChatAnswer", "Documents", "EXIT", "Status", "Warehouse", "_Audit",
    "_time_words", "_without_spans", "ask", "completeness_notes", "documents_for", "entity_terms",
    "forecasts_for", "get_providers", "golden_sql", "group_answer", "knowledge", "last_dates", "main",
    "not_understood", "render", "series_answer", "template_answer", "with_separators",
]
