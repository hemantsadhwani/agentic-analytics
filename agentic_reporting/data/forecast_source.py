"""Rows for a report section from a forecast tool, in the same shape as SQL rows (ADR-0013).

A section with ``source: {tool: forecast.get_forecast, args: {...}}`` gets its table from the
forecast MCP server (``forecasting/client.py``). The table becomes a ``QueryResult`` through
``query.table_result``, the same function SQL rows go through, so its numbers become facts
the checker knows, exactly like query numbers.

Three outcomes, kept apart on purpose:

* **ok**: rows, facts and the tool's ``meta`` (which run, model and data made them).
* **unavailable**: the server refused (a status such as ``unknown_series``), or it failed
  (``RuntimeError``, for example no store file), or the MCP client is not installed. The
  section is not drafted and says why; the rest of the report carries on.
* **a spec mistake** (unknown tool, bad arguments): ``ValueError``. The spec check at load
  time should already have caught it, so here it is a bug, and it stops the run.
"""

from __future__ import annotations

from typing import Any

from agentic_reporting.data.query import table_result
from agentic_reporting.data.spec import TOOL_PREFIX

# A refusal status, in words a report reader understands.
REFUSALS = {
    "unknown_series": "the forecast store has no such series",
    "too_short": "the series has too little history to forecast",
    "stale": "the forecast store is older than the month asked for",
    "out_of_horizon": "the months asked for are beyond the forecast horizon",
    "no_data": "the forecast store has nothing for this request",
}
EMPTY: dict[str, Any] = table_result([], []).to_dict()


def call_forecast(source: dict[str, Any], store: str | None) -> dict[str, Any]:
    """One tool call over MCP (in-process transport). ``store=None`` lets the client pick
    ``FORECAST_STORE``, else its default path. Imported here, so a report with no forecast
    section never needs the ``mcp`` package."""
    from forecasting.client import call_tool
    return call_tool(source["tool"].removeprefix(TOOL_PREFIX), source.get("args") or {}, store=store)


def refusal_reason(table: dict[str, Any]) -> str:
    """``unknown_series: the forecast store has no such series`` plus the tool's note, if any."""
    status = table["status"]
    reason = f"{status}: {REFUSALS.get(status, 'the forecast server refused')}"
    note = (table.get("meta") or {}).get("note")
    return f"{reason}; {note}" if note else reason


def fetch_section(source: dict[str, Any], store: str | None
                  ) -> tuple[dict[str, Any], dict[str, Any] | None, str | None]:
    """Return ``(query, meta, failure)`` for one section.

    ``query`` is a ``QueryResult`` as a dict (empty when unavailable), ``meta`` is the tool's
    provenance (None when the server never answered), ``failure`` is a plain reason or None.
    """
    try:
        table = call_forecast(source, store)
    except ImportError as exc:          # the [mcp] extra is not installed
        return EMPTY, None, f"the forecast client needs the {exc.name or 'mcp'} package"
    except RuntimeError as exc:         # server-side failure, for example no store file
        return EMPTY, None, str(exc)
    if table["status"] != "ok":
        return table_result(table["columns"], []).to_dict(), table["meta"], refusal_reason(table)
    return table_result(table["columns"], table["rows"]).to_dict(), table["meta"], None
