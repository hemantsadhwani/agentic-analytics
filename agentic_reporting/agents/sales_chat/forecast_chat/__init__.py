"""Forecast questions in the chatbot: a model picks the MCP tool, code checks the pick.

    "What demand do we expect for Bikes in Germany next quarter?"

The rule of this route: **the model chooses the tool and the slots; code supplies and
verifies every value** (ADR-0018). It mirrors the SQL route, where the model writes SQL and
code resolves the filters and dates first and checks they are in the SQL.

1. **Is it a forecast question?** A word list, no model (``is_forecast_question``). A
   forecast-worded question never goes to the SQL route, so it is never answered from history.
2. **Understand, in code.** Names come from the value index. Forecasts exist by product
   category and sales territory region only; any other name (a subcategory, a model, a
   country) is refused, with its parent category or region offered when the hierarchy has
   exactly one. The unit is units sold; a money word ("sales") is refused with a "units"
   rephrase. Words nobody understood stop the run, as on the SQL route. Time words become a
   horizon ("next quarter" = 3 months) or months (YYYY-MM), counted from the last month the
   model saw (read from the store, not from today).
3. **The model picks** one tool from the server's own list (``forecasting.client.list_tools``)
   and fills its arguments from the RESOLVED block. Code first narrows the list to the tools
   that fit what was named and what the question asks for (``offered_tools``: "why" → the
   explain tool, "which series" → the listing, an accuracy word → the backtest report).
4. **Code checks the pick** (``check_pick``): a listed tool, arguments that fit its schema,
   every value one code resolved, nothing resolved left out. One repair turn, then refuse.
   First, arguments code did not resolve and the tool does not require are dropped and
   recorded (``drop_unasked``): code owns the arguments, the model only picks the tool.
5. **Call the tool over MCP.** A status other than ``ok`` is a plain refusal.
6. **Answer.** A table of one of the five known tools: code writes the sentence, each number
   next to what its row and column say it is (``tool_sentence``; 8 Dec 2026). Any other table
   (a tool the chat has not seen): one row is a template sentence; more rows, the model writes
   one or two sentences, checked by the number checker and a hedge rule; one repair; else
   template lines.
"""

from agentic_reporting.agents.sales_chat.forecast_chat.model_sentence import hedge_problems, write_answer
from agentic_reporting.agents.sales_chat.forecast_chat.route import (
    NOT_SET_UP,
    Forecasts,
    call,
    forecast_answer,
)
from agentic_reporting.agents.sales_chat.forecast_chat.sentences import drivers_sentence, months_sentence
from agentic_reporting.agents.sales_chat.forecast_chat.time_words import (
    NEXT_RE,
    is_forecast_question,
    time_slots,
)
from agentic_reporting.agents.sales_chat.forecast_chat.tool_offer import fitting_tools, offered_tools
from agentic_reporting.agents.sales_chat.forecast_chat.tool_pick import (
    QUESTION_MARKER,
    RESOLVED_MARKER,
    check_pick,
    drop_unasked,
)

__all__ = [
    "Forecasts", "NEXT_RE", "NOT_SET_UP", "QUESTION_MARKER", "RESOLVED_MARKER", "call", "check_pick",
    "drivers_sentence", "drop_unasked", "fitting_tools", "forecast_answer", "hedge_problems",
    "is_forecast_question", "months_sentence", "offered_tools", "time_slots", "write_answer",
]
