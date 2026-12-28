"""What a Step Functions definition may hold so that ``eval/state_machine.py`` can run it.

    check(spec)          # ValueError, with the place, for anything the interpreter does not do

A field that is not named here is refused, at every level: the machine itself, a state, a retrier, a
catcher, a choice, a map's processor, the parameters. Otherwise a field could change what AWS does
and the tests would not know. The limits on numbers are the service's own.
"""

from __future__ import annotations

from typing import Any

INVOKE = "arn:aws:states:::lambda:invoke"
WAIT = f"{INVOKE}.waitForTaskToken"
MACHINE = {"Comment", "StartAt", "TimeoutSeconds", "States"}
EVERYWHERE = {"Type", "Comment", "Next", "End"}
KNOWN = {
    "Task": {"Resource", "Parameters", "TimeoutSeconds", "ResultPath", "OutputPath", "Retry", "Catch"},
    "Map": {"ItemsPath", "MaxConcurrency", "ItemSelector", "ItemProcessor", "ResultPath", "Retry", "Catch"},
    "Choice": {"Choices", "Default"}, "Pass": set(), "Succeed": set(), "Fail": {"Error", "Cause"}}
RETRIER = {"ErrorEquals", "IntervalSeconds", "MaxAttempts", "BackoffRate", "JitterStrategy",
           "MaxDelaySeconds"}
CATCHER = {"ErrorEquals", "ResultPath", "Next"}
RULE = {"Variable", "StringEquals", "Next"}


def check(spec: dict[str, Any]) -> None:
    _only("the definition", spec, MACHINE)
    _whole("the definition", spec, "TimeoutSeconds", 1)
    _states(spec["StartAt"], spec["States"])


def _states(first: str, states: dict[str, Any]) -> None:
    if first not in states:
        raise ValueError(f"starts at {first}, which does not exist")
    for name, state in states.items():
        kind = state["Type"]
        if kind not in KNOWN:
            raise ValueError(f"state {name}: type {kind} is not supported here")
        _only(f"state {name}", state, EVERYWHERE | KNOWN[kind])
        for retrier in state.get("Retry", []):
            _retrier(f"a retry of {name}", retrier)
        for catcher in state.get("Catch", []):
            _only(f"a catch of {name}", catcher, CATCHER)
        for key in ("Retry", "Catch"):
            _all_comes_last(f"{key} of {name}", state.get(key, []))
        if kind == "Choice":
            _choices(name, state["Choices"])
        elif kind == "Task":
            _task(name, state)
        elif kind == "Map":
            _map(name, state)
        _leads(name, state, states)


def _task(name: str, state: dict[str, Any]) -> None:
    if state["Resource"] not in (INVOKE, WAIT):
        raise ValueError(f"state {name}: resource {state['Resource']}")
    _only(f"the parameters of {name}", state["Parameters"], {"FunctionName", "Payload", "Payload.$"})
    _whole(f"state {name}", state, "TimeoutSeconds", 1)
    _paths(f"the parameters of {name}", state["Parameters"])


def _map(name: str, state: dict[str, Any]) -> None:
    inner = state["ItemProcessor"]
    _only(f"the processor of {name}", inner, {"ProcessorConfig", "StartAt", "States"})
    if inner["ProcessorConfig"] != {"Mode": "INLINE"}:
        raise ValueError(f"the processor of {name}: only an inline map is supported here")
    _whole(f"state {name}", state, "MaxConcurrency", 1)
    _paths(f"the items of {name}", state["ItemSelector"])
    _states(inner["StartAt"], inner["States"])


def _choices(name: str, choices: list[dict[str, Any]]) -> None:
    for rule in choices:
        if set(rule) != RULE:
            raise ValueError(f"a choice of {name}: {sorted(rule)} instead of {sorted(RULE)}")


def _retrier(where: str, retrier: dict[str, Any]) -> None:
    _only(where, retrier, RETRIER)
    if _whole(where, retrier, "MaxAttempts", 0) == 0:
        return
    first = _whole(where, retrier, "IntervalSeconds", 1)
    if _whole(where, retrier, "MaxDelaySeconds", 1) <= first:
        raise ValueError(f"{where}: MaxDelaySeconds must be above IntervalSeconds")
    if retrier["BackoffRate"] < 1:
        raise ValueError(f"{where}: BackoffRate below 1")
    if retrier.get("JitterStrategy", "NONE") not in ("FULL", "NONE"):
        raise ValueError(f"{where}: JitterStrategy {retrier['JitterStrategy']}")


def _all_comes_last(where: str, rules: list[dict[str, Any]]) -> None:
    """The service refuses ``States.ALL`` next to another name, or before another rule."""
    for number, rule in enumerate(rules, 1):
        if "States.ALL" in rule["ErrorEquals"] and (len(rule["ErrorEquals"]) > 1 or number < len(rules)):
            raise ValueError(f"{where}: States.ALL must stand alone and last")


def _leads(name: str, state: dict[str, Any], states: dict[str, Any]) -> None:
    leads = [state[key] for key in ("Next", "Default") if key in state]
    leads += [rule["Next"] for rule in [*state.get("Choices", []), *state.get("Catch", [])]]
    if missing := set(leads) - set(states):
        raise ValueError(f"state {name} leads to {sorted(missing)}")


def _paths(where: str, template: Any) -> None:
    """A value taken from the data must be a plain path: no function of the service is done here."""
    for key, value in template.items():
        if isinstance(value, dict):
            _paths(where, value)
        elif key.endswith(".$") and not str(value).startswith("$"):
            raise ValueError(f"{where}: {key} = {value} is not supported here")


def _only(where: str, held: dict[str, Any], known: set[str]) -> None:
    if strange := set(held) - known:
        raise ValueError(f"{where}: not supported here: {sorted(strange)}")


def _whole(where: str, held: dict[str, Any], key: str, least: int) -> int:
    value = held.get(key)
    if not isinstance(value, int) or value < least:
        raise ValueError(f"{where}: {key} is {value}, it must be a whole number of at least {least}")
    return value
