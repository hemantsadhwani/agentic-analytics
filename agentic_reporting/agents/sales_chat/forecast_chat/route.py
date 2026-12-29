"""The route: a forecast question in, a ``ChatAnswer`` out, through one checked MCP tool call."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agentic_reporting.agents.sales_chat.chat import ChatAnswer, Warehouse
from agentic_reporting.agents.sales_chat.chat.words import _time_words
from agentic_reporting.agents.sales_chat.forecast_chat.model_sentence import write_answer
from agentic_reporting.agents.sales_chat.forecast_chat.names import UNIT_METRIC, Understood, understand
from agentic_reporting.agents.sales_chat.forecast_chat.sentences import row_sentence, tool_sentence
from agentic_reporting.agents.sales_chat.forecast_chat.time_words import time_slots
from agentic_reporting.agents.sales_chat.forecast_chat.tool_offer import TIME_KEYS, offered_tools
from agentic_reporting.agents.sales_chat.forecast_chat.tool_pick import pick_checked
from agentic_reporting.core import progress
from agentic_reporting.core.prompt_guard import safe_error
from agentic_reporting.core.providers.base import ProviderUnavailable, ToolChoice
from agentic_reporting.data.query import table_result


@dataclass
class Forecasts:
    """Where the forecasts are and who picks the tool. ``store=None``: the client's default
    (``FORECAST_STORE``, else ``forecasting/out/forecast_store.sqlite``)."""
    store: str | None
    picker: Any
    transport: str = "inprocess"


NOT_SET_UP = ("Forecasts are not set up here, so I cannot answer a forecast question. I will "
              "not answer it from past sales instead: history is not a forecast.")


def list_tools(fc: Forecasts) -> list[dict[str, Any]]:
    """The tools the forecast server offers, each with its input schema."""
    from forecasting.client import list_tools as listed
    return listed(store=fc.store, transport=fc.transport)


def call(fc: Forecasts, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Call one forecast tool over MCP; the table it returned."""
    from forecasting.client import call_tool
    return call_tool(name, args, store=fc.store, transport=fc.transport)


def store_meta(fc: Forecasts) -> dict[str, Any]:
    """The store's provenance (run, model, trained through): every tool returns it; the
    smallest call is the one total series."""
    return call(fc, "list_series", {"level": "total"})["meta"]


FORECAST_LINE = {"words": "forecast", "meaning": "Units sold, forecast",
                 "detail": "Internet and reseller orders together: the governed metric "
                           f"{UNIT_METRIC}, forecast by month.", "source": "governed metric"}


def read_as(got: Understood, time_note: str | None, idx: Any, db: Any) -> list[dict[str, str]]:
    """The "Understood as" lines of a forecast question (``understood``)."""
    from agentic_reporting.agents.sales_chat.understood import entity_line, note_line, safe_hierarchy
    h = safe_hierarchy(db, idx)
    return [FORECAST_LINE, *(entity_line(m, h) for m in got.names), *note_line(time_note)]


@dataclass(frozen=True)
class CheckedCall:
    """A tool call code has checked: the model's pick, the arguments code resolved from the
    question, and the notes on how its time words were read."""
    choice: ToolChoice
    resolved: dict[str, Any]
    notes: list[str]


def forecast_answer(question: str, warehouse: Warehouse, fc: Forecasts | None,
                    answer_provider: Any) -> ChatAnswer:
    """A forecast question answered from the forecast store through a checked tool call."""
    if fc is None:
        return ChatAnswer("unavailable", question, NOT_SET_UP, route="forecast")
    idx, db = warehouse.index, warehouse.db
    with progress.stage("understand"):
        got = understand(question, warehouse.schema, idx)
    if isinstance(got, ChatAnswer):
        return got
    try:
        with progress.stage("list_tools"):
            tools, meta = list_tools(fc), store_meta(fc)
    except (ImportError, RuntimeError, OSError) as e:
        return ChatAnswer("unavailable", question, f"Forecasts are not available here: {safe_error(e)}",
                          route="forecast")
    slots, time_note = time_slots(got.rest, meta["trained_through"])
    resolved = {**got.resolved, **slots}
    notes = got.notes + ([time_note] if time_note else [])
    lines = read_as(got, time_note, idx, db)
    # Time words code understood but did not turn into months: a model's period may be the
    # user's, so it is never dropped (``drop_unasked``); the check judges it.
    keep = frozenset(TIME_KEYS) if _time_words(got.rest) and not slots else frozenset()
    try:
        offered = offered_tools(got.rest, tools, resolved)
        choice, problems, repaired, spent, dropped = pick_checked(question, resolved, offered,
                                                                  fc.picker, keep)
    except (ValueError, ProviderUnavailable) as e:
        return ChatAnswer("unavailable", question, f"The tool picker is not available: {safe_error(e)}",
                          route="forecast")
    ans = ChatAnswer("refused", question, "", route="forecast", understood=lines,
                     model=f"{choice.provider}/{choice.model}", input_tokens=int(spent[0]),
                     output_tokens=int(spent[1]), cost_usd=float(spent[2]),
                     tool={"name": choice.tool, "arguments": choice.arguments, "path": choice.path,
                           "repaired": repaired, "problems": problems, "resolved": resolved,
                           "dropped": dropped, "offered": [t["name"] for t in offered]})
    if problems:
        ans.text = _unsafe_pick_text(problems, resolved, offered)
        return ans
    return run_tool(ans, fc, CheckedCall(choice, resolved, notes), answer_provider)


def _unsafe_pick_text(problems: list[str], resolved: dict[str, Any], offered: list[dict[str, Any]]) -> str:
    """Why no tool was called, and how to ask instead when code knows it."""
    text = "I will not call a forecast tool I cannot check: " + " ".join(problems)
    if "from_period" in resolved:
        text += (" Ask for future months as 'next month', 'next quarter' or 'next N "
                 "months'; past months can be compared as 'forecast vs actual'.")
    if len(offered) != 1:
        return text
    needs = [k for k in offered[0]["input_schema"].get("required", []) if k not in resolved]
    if needs:
        text += (f" This question needs {offered[0]['name']}, which needs "
                 f"{' and '.join(needs)}; the question gives none"
                 + (", so name one month, such as 'next month'." if "period" in needs else "."))
    return text


def run_tool(ans: ChatAnswer, fc: Forecasts, checked: CheckedCall, answer_provider: Any) -> ChatAnswer:
    """Call the checked tool; answer from its table by template, else by a checked sentence."""
    from agentic_reporting.data.forecast_source import refusal_reason
    choice, resolved, notes = checked.choice, checked.resolved, checked.notes
    try:
        with progress.stage("call_tool", tool=str(choice.tool)):
            table = call(fc, str(choice.tool), choice.arguments)
    except (RuntimeError, ValueError) as e:
        ans.status, ans.text = "unavailable", f"The forecast tool failed: {safe_error(e)}"
        return ans
    ans.forecast_meta = table["meta"]
    ans.assumptions = assumptions(table["meta"], notes, resolved)
    if table["status"] != "ok":
        ans.text = f"No forecast for this. {refusal_reason(table).rstrip('.')}."
        if table["status"] == "out_of_horizon":
            from forecasting.contracts import HORIZON
            ans.text += f" The store holds {HORIZON} months ahead of {table['meta']['trained_through']}."
        return ans
    result = table_result(table["columns"], table["rows"])
    ans.status, ans.columns, ans.rows = "answered", result.columns, result.rows
    with progress.stage("write_answer"):
        text = tool_sentence(result.columns, result.rows, resolved)
        if text is None and len(result.rows) == 1:
            text = row_sentence(result.columns, result.rows[0])
    if text is not None:
        ans.text, ans.answer_mode = text, "template"
        return ans
    write_answer(ans, result, answer_provider, resolved)
    return ans


def assumptions(meta: dict[str, Any], notes: list[str], resolved: dict[str, Any]) -> list[str]:
    """What the answer rests on: the unit, the model, the range and how the words were read."""
    from agentic_reporting.agents.report.render import forecast_line
    out = ["the forecasts are units sold, internet and reseller orders together (the governed "
           f"metric {UNIT_METRIC})",
           f"model {meta['model_name']} version {meta['model_version']}, trained on actuals "
           f"through {meta['trained_through']}",
           "p10 and p90 are the low and high ends of an 80% range: the actual month should land "
           "inside it about 8 times in 10 by design; p50 is the middle forecast. Ask 'How "
           "accurate is the forecast?' for how often the range held in backtests", *notes]
    if "series_id" not in resolved:
        out.append("a territory has no forecast of its own: each category in it is shown, and "
                   "the p10 and p90 of different categories do not add up")
    if meta.get("source") == "backtest":
        out.append("these past forecasts come from the backtest (made as if at each past "
                   "month), not from forecasts published at the time")
    return [*out, f"provenance: {forecast_line(meta)}"]
