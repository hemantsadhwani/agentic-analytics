"""Steps 3 and 4: the model picks a tool, code checks the pick, with one repair turn."""

from __future__ import annotations

import json
from typing import Any

from agentic_reporting.agents.sales_chat.forecast_chat.tool_offer import carriers_of
from agentic_reporting.core import progress, prompts, tracing
from agentic_reporting.core.providers.base import ToolChoice, pick_tool

INFERRED = {"level"}           # worked out by code, not named by the user


QUESTION_MARKER = "QUESTION:"
RESOLVED_MARKER = "RESOLVED_JSON:"
PICK_MAX_TOKENS = 300
PICK_PROMPT = prompts.load("sales_chat", "forecast_pick")


def pick_message(question: str, resolved: dict[str, Any], problems: list[str] | None = None,
                 previous: dict[str, Any] | None = None) -> str:
    """The picker's input: the question, the resolved values, and after a bad pick its problems."""
    parts = [QUESTION_MARKER, question, "", RESOLVED_MARKER, json.dumps(resolved, sort_keys=True)]
    if problems:
        parts += ["", "REPAIR: your previous choice was rejected by the code check.",
                  f"Previous choice: {json.dumps(previous, sort_keys=True)}",
                  "Problems: " + " ".join(problems), "Choose again, following the rules."]
    return "\n".join(parts)


def check_pick(tool: str | None, args: dict[str, Any], tools: list[dict[str, Any]],
               resolved: dict[str, Any]) -> list[str]:
    """Every reason the pick is not safe to call, as plain sentences. Pure: no MCP, no model.

    The tool must be listed; the arguments must fit its JSON schema; every argument must be
    a value code resolved (or the tool's own default); nothing resolved may be dropped."""
    listed = {t["name"]: t for t in tools}
    if tool not in listed:
        return [f"'{tool}' is not a tool the forecast server offers for this question "
                f"({', '.join(listed)})."]
    schema = listed[tool]["input_schema"]
    props = schema.get("properties", {})
    problems = schema_problems(args, schema)
    for k, v in args.items():
        if k in resolved and v != resolved[k]:
            problems.append(f"{k} is {v!r}, but the question gives {resolved[k]!r}.")
        elif k not in resolved and v != props.get(k, {}).get("default"):
            problems.append(f"{k} is {v!r}, but the question gives no {k}; leave it out.")
    for k, v in resolved.items():
        default = props.get(k, {}).get("default")
        if k in props and k not in args and default != v and not (k in INFERRED and default is None):
            problems.append(f"{k} {v!r} was left out, so the tool would use {default!r} instead.")
    for what, carriers in carriers_of(resolved).items():
        if not set(carriers) & set(props):
            problems.append(f"{tool} cannot take {what}; its answer would be about more than "
                            "was asked.")
    return problems


def drop_unasked(tool: str | None, args: dict[str, Any], tools: list[dict[str, Any]],
                 resolved: dict[str, Any], keep: frozenset[str] = frozenset()
                 ) -> tuple[dict[str, Any], dict[str, Any]]:
    """Code owns the arguments; the model only picks the tool. Split the model's arguments
    into those the check will judge and those dropped before it (name → the model's value).

    Dropped: an argument code did not resolve, that the tool's schema does not require, and
    that is not in ``keep``; and an inferred ``level`` for a tool whose level defaults to null
    (a listing). Pure: no MCP, no model. An unlisted tool keeps everything (the check refuses
    it anyway).

    Found on 8 Dec 2026, live on dev and prod: Gemma 3 12B fills optional arguments the
    question never gave (``territory: "All Regions"``, ``to_period: "2024-03"``), repeats it
    in the repair turn, and plain questions were refused."""
    # Why dropping cannot change what is asked: every name or time the user gave is either
    # resolved by code or stops the run before the pick (an unknown word is not_understood; a
    # subcategory, country or money word is refused). So an unresolved argument is never the
    # user's; it is the model's guess. Dropping it leaves exactly the call a faithful pick
    # makes (rule 4 of prompts/forecast_pick.md: the tool's default applies), which the check already
    # accepts. Resolved values are never dropped: a wrong one, or one left out, still goes to
    # repair and then refusal, and so does a required argument code did not resolve. The one
    # gap: time words code understood but did not turn into months ("year over year"). There
    # the model's period may be the user's, so the caller keeps the time keys and the check
    # refuses them as before.
    # Not covered (no code rule exists for it): the model's choice of tool. A wrong tool whose
    # invented arguments used to get it refused by accident is now called with the resolved
    # values; it can still only carry what was asked (``carriers_of``).
    #
    # An inferred value (``level``: code works it out from which names were given, the user
    # never says it) picks a series. A tool whose argument defaults to null lists ("all
    # levels"): there the user named no level, so the inferred one is dropped too. Without
    # this, "How accurate is the forecast?" showed the total series only (8 Dec 2026).
    listed = {t["name"]: t for t in tools}
    if tool not in listed:
        return dict(args), {}
    schema = listed[tool]["input_schema"]
    required, props = set(schema.get("required", [])), schema.get("properties", {})
    kept: dict[str, Any] = {}
    for k, v in args.items():
        lists_all_levels = k in INFERRED and k in props and props[k].get("default") is None
        if k in required or k in keep or (k in resolved and not lists_all_levels):
            kept[k] = v
    return kept, {k: v for k, v in args.items() if k not in kept}


def schema_problems(args: dict[str, Any], schema: dict[str, Any]) -> list[str]:
    """The arguments against the tool's own JSON schema (as the server lists it)."""
    from jsonschema import Draft202012Validator
    return [f"arguments: {e.message}." for e in Draft202012Validator(schema).iter_errors(args)]


def pick_checked(question: str, resolved: dict[str, Any], tools: list[dict[str, Any]],
                 picker: Any, keep: frozenset[str] = frozenset()
                 ) -> tuple[ToolChoice, list[str], bool, list[int | float], dict[str, Any]]:
    """One pick, checked; one repair turn naming what was wrong. Returns the last choice
    (its arguments after ``drop_unasked``: what would be sent), its problems (empty = safe),
    whether a repair was needed, the usage spent, and what was dropped from that choice."""
    problems: list[str] = []
    previous: dict[str, Any] | None = None
    spent: list[int | float] = [0, 0, 0.0]
    for attempt in range(2):
        msg = pick_message(question, resolved, problems or None, previous)
        with progress.stage("pick_tool"), tracing.using(PICK_PROMPT):
            choice = pick_tool(picker, system=PICK_PROMPT.text, max_tokens=PICK_MAX_TOKENS,
                               messages=[{"role": "user", "content": msg}], tools=tools)
        spent = [spent[0] + choice.input_tokens, spent[1] + choice.output_tokens,
                 spent[2] + choice.cost_usd]
        with progress.stage("check_pick"):
            args, dropped = drop_unasked(choice.tool, choice.arguments, tools, resolved, keep)
            choice = choice.model_copy(update={"arguments": args})
            problems = check_pick(choice.tool, args, tools, resolved)
        if not problems:
            return choice, [], attempt == 1, spent, dropped
        previous = {"tool": choice.tool, "arguments": args}
    return choice, problems, True, spent, dropped
