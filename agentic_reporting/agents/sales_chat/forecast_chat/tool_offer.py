"""Which tools fit what was named and what the question asks for. The model picks among these only."""

from __future__ import annotations

from typing import Any

TIME_KEYS = ("horizon_months", "period", "from_period", "to_period")


def fitting_tools(tools: list[dict[str, Any]], resolved: dict[str, Any]) -> list[dict[str, Any]]:
    """The tools that could answer this question: each can take everything the user named,
    and needs nothing the question does not give. The model then picks among these only.

    Found on 5 Dec 2026, live on AWS: for "Bikes in Germany next quarter" Gemma 3 12B chose
    forecast_vs_actual (a tool about past months) and invented a month, twice. The check
    refused, correctly, but the user got no answer. Code already knows which tools cannot
    fit, so it does not offer them. If none fit, the full list goes on and the check refuses."""
    return [t for t in tools if fits(t, resolved)] or tools


def fits(tool: dict[str, Any], resolved: dict[str, Any]) -> bool:
    """The tool can take everything the user named and needs nothing the question lacks."""
    schema = tool["input_schema"]
    props = schema.get("properties", {})
    needs = [k for k in schema.get("required", []) if k not in resolved]
    return not needs and all(set(c) & set(props) for c in carriers_of(resolved).values())


# What the question asks for, by its words, and the tools that answer that, in order of
# preference. Found on 8 Dec 2026, live: Gemma 3 12B answered "Which series can you
# forecast?" with forecast_vs_actual and "Why is the Bikes forecast ...?" with get_forecast.
# Each tool's own description says what it is for (forecasting/mcp_server.DESCRIPTIONS);
# these words are the questions those descriptions answer. First matching rule wins.
INTENTS: list[tuple[tuple[str, ...], tuple[str, ...]]] = [
    (("forecast vs actual", "forecast versus actual", "forecasts vs actuals", "against actual",
      "against actuals", "how did the forecast do"), ("forecast_vs_actual",)),
    (("why", "explain", "explained", "driver", "drivers"), ("explain_forecast",)),
    (("accuracy", "accurate", "error", "errors", "backtest", "how good", "how well"),
     ("backtest_report", "forecast_vs_actual")),     # a named series: its months vs actuals
    (("which series", "what series", "what can you forecast", "what do you forecast"),
     ("list_series",)),
]


LOOSE = {"how good", "how well"}      # accuracy words only when no future months are named


def offered_tools(rest: str, tools: list[dict[str, Any]], resolved: dict[str, Any]
                  ) -> list[dict[str, Any]]:
    """The tools the model may pick from. Pure: no MCP, no model.

    ``rest`` is the question without its names. When an intent rule matches, only its first
    listed tool that fits is offered; if none of its tools fits, they are all offered and the
    check refuses (a refusal, never another tool's answer to a different question). No intent
    word, or none of the rule's tools listed by the server: ``fitting_tools``, as before."""
    from agentic_reporting.agents.report.skill_checks import has_word
    listed = {t["name"]: t for t in tools}
    # "How well will Bikes sell next quarter?" asks for a forecast, not for its accuracy: the
    # two loose accuracy phrases do not count when the question names months ahead.
    ahead = "horizon_months" in resolved
    for words, names in INTENTS:
        if any(has_word(rest, w) for w in words if not (ahead and w in LOOSE)):
            mine = [listed[n] for n in names if n in listed]
            if not mine:
                break
            return next(([t] for t in mine if fits(t, resolved)), mine)
    return fitting_tools(tools, resolved)


def carriers_of(resolved: dict[str, Any]) -> dict[str, list[str]]:
    """Each thing the user named, and the resolved arguments that can carry it."""
    out = {}
    ids = ["series_id"] if "series_id" in resolved else []
    for key in ("category", "territory"):
        if key in resolved:
            out[f"the {key} {resolved[key]!r}"] = [key, *ids]
    times = [k for k in TIME_KEYS if k in resolved]
    if times:
        out["the period asked for"] = times
    return out
