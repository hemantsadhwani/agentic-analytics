"""Run a Step Functions definition in this process: the SAME file Terraform deploys.

    machine = StateMachine(definition(FILE, function_arn="fn", ...), invoke=lambda payload: ...)
    machine.start_execution(stateMachineArn="arn", name="job-1", input='{"job": "job-1"}')
    machine.run("job-1")                          # until it ends or waits for a task token
    machine.send_task_success(taskToken=token, output="{}")
    machine.expire("job-1")                       # the wait's time limit passes

It is a small interpreter for the tests and the offline eval, not a copy of the service. It knows
Task (``lambda:invoke``, with and without ``waitForTaskToken``), Map (inline), Choice (on one
string), Pass, Succeed and Fail; Retry, Catch, Parameters, ItemSelector, ResultPath, OutputPath.
Anything else in a definition raises, so a definition can never pass here because a part of it
was not looked at. Waiting times are added up, not waited. ``start_execution`` and
``send_task_success`` have the names, arguments and errors of the AWS client.

``Died`` stands for a worker that stopped without a word: AWS then reports ``Lambda.Unknown``.
"""

from __future__ import annotations

import copy
import json
import re
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

INVOKE = "arn:aws:states:::lambda:invoke"
WAIT = f"{INVOKE}.waitForTaskToken"
KNOWN = {
    "Task": {"Resource", "Parameters", "TimeoutSeconds", "ResultPath", "OutputPath", "Retry", "Catch"},
    "Map": {"ItemsPath", "MaxConcurrency", "ItemSelector", "ItemProcessor", "ResultPath", "Retry", "Catch"},
    "Choice": {"Choices", "Default"}, "Pass": set(), "Succeed": set(), "Fail": {"Error", "Cause"}}
EVERYWHERE = {"Type", "Comment", "Next", "End"}


class Died(BaseException):
    """The worker stopped in the middle: no answer, no error of its own."""


class ExecutionAlreadyExists(Exception):  # noqa: N818  (AWS's own name)
    pass


class TaskDoesNotExist(Exception):  # noqa: N818
    pass


class TaskTimedOut(Exception):  # noqa: N818
    pass


class InvalidToken(Exception):  # noqa: N818
    pass


class _Exceptions:
    ExecutionAlreadyExists, TaskDoesNotExist = ExecutionAlreadyExists, TaskDoesNotExist
    TaskTimedOut, InvalidToken = TaskTimedOut, InvalidToken


@dataclass
class _Failure(Exception):  # noqa: N818
    """A state that failed: what Retry and Catch look at."""
    error: str
    cause: str = ""


class _Waiting(Exception):  # noqa: N818
    """Nothing runs: the execution waits for its token."""


def definition(path: Path, **values: Any) -> dict[str, Any]:
    """The file with its ``${name}`` places filled, as Terraform's ``templatefile`` does. Every
    place must be given, and every value must have a place."""
    text = path.read_text(encoding="utf-8")
    places = set(re.findall(r"\$\{(\w+)\}", text))
    if places != set(values):
        raise ValueError(f"places {sorted(places)}, values {sorted(values)}")
    return json.loads(re.sub(r"\$\{(\w+)\}", lambda m: str(values[m.group(1)]), text))


@dataclass
class Execution:
    name: str
    input: str
    state: str
    data: Any
    status: str = "RUNNING"             # RUNNING | SUCCEEDED | FAILED
    error: str = ""
    token: str = ""                     # what the state that waits is answered with
    answer: str | None = None
    timed_out: bool = False
    path: list[str] = field(default_factory=list)       # every state entered, in order
    attempts: dict[int, int] = field(default_factory=dict)
    pause_seconds: float = 0.0          # what the retries would have waited


class StateMachine:
    exceptions = _Exceptions

    def __init__(self, spec: dict[str, Any], invoke: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
        self.spec, self.invoke = spec, invoke
        self.executions: dict[str, Execution] = {}
        self._lock = threading.Lock()
        _look_over(spec["States"])

    # --- the AWS client's calls ---------------------------------------------------------------------

    def start_execution(self, *, stateMachineArn: str, name: str, input: str) -> dict[str, Any]:  # noqa: N803
        if not re.fullmatch(r"[0-9A-Za-z_-]{1,80}", name):
            raise ValueError(f"bad execution name {name!r}")
        there = self.executions.get(name)
        if there is None:
            first = self.spec["StartAt"]
            self.executions[name] = Execution(name, input, first, json.loads(input), path=[first])
        elif there.status != "RUNNING" or there.input != input:
            raise ExecutionAlreadyExists(name)
        return {"executionArn": f"{stateMachineArn}:{name}"}

    def send_task_success(self, *, taskToken: str, output: str) -> dict[str, Any]:  # noqa: N803
        found = next((e for e in self.executions.values() if e.token == taskToken), None)
        if found is None:
            raise TaskDoesNotExist(taskToken)
        found.answer, found.token = output, ""
        return {}

    # --- running it -----------------------------------------------------------------------------------

    def run(self, name: str) -> Execution:
        """Go on until the execution ends or waits."""
        execution = self.executions[name]
        while execution.status == "RUNNING":
            try:
                self._one(execution, self.spec["States"])
            except _Waiting:
                break
        return execution

    def waits(self, name: str) -> bool:
        return self.executions[name].status == "RUNNING" and bool(self.executions[name].token)

    def expire(self, name: str) -> None:
        """The time limit of the state that waits has passed."""
        self.executions[name].timed_out = True

    def _one(self, execution: Execution, states: dict[str, Any]) -> None:
        """Run the current state once, and move."""
        state = states[execution.state]
        kind = state["Type"]
        if kind == "Succeed":
            execution.status = "SUCCEEDED"
            return
        if kind == "Fail":
            execution.status, execution.error = "FAILED", state["Error"]
            return
        if kind == "Choice":
            _move(execution, _chosen(state, execution.data), execution.data)
            return
        try:
            result = execution.data if kind == "Pass" else self._work(execution, state)
        except _Failure as failure:
            self._failed(execution, state, failure)
            return
        out = _put(state.get("ResultPath", "$"), execution.data, result)
        _move(execution, None if state.get("End") else state["Next"], _get(state.get("OutputPath", "$"), out))

    def _work(self, execution: Execution, state: dict[str, Any]) -> Any:
        if state["Type"] == "Map":
            return self._map(execution, state)
        if state["Resource"] == WAIT:
            return self._ask_and_wait(execution, state)
        return {"StatusCode": 200, "Payload": self._call(state, execution.data, {})}

    def _call(self, state: dict[str, Any], data: Any, context: dict[str, Any]) -> Any:
        payload = _fill(state["Parameters"], data, context)["Payload"]
        try:
            out = self.invoke(json.loads(json.dumps(payload)))
        except Died as died:
            raise _Failure("Lambda.Unknown", "the worker stopped") from died
        except Exception as e:  # noqa: BLE001  AWS reports the class name of what the function raised
            raise _Failure(type(e).__name__, str(e)) from e
        return json.loads(json.dumps(out))

    def _ask_and_wait(self, execution: Execution, state: dict[str, Any]) -> Any:
        if execution.timed_out:
            execution.timed_out, execution.token = False, ""
            raise _Failure("States.Timeout")
        if not execution.token and execution.answer is None:
            execution.token = uuid.uuid4().hex
            try:
                self._call(state, execution.data, {"Task": {"Token": execution.token}})
            except _Failure:
                execution.token, execution.answer = "", None        # a dead attempt's token wakes nothing
                raise
        if execution.answer is None:
            raise _Waiting
        answer, execution.answer = json.loads(execution.answer), None
        return answer

    def _map(self, execution: Execution, state: dict[str, Any]) -> list[Any]:
        items, inner = _get(state["ItemsPath"], execution.data), state["ItemProcessor"]

        def one(item: Any) -> Any:
            data = _fill(state["ItemSelector"], execution.data, {"Map": {"Item": {"Value": item}}})
            sub = Execution(execution.name, "", inner["StartAt"], data)
            while sub.status == "RUNNING":
                self._one(sub, inner["States"])
            with self._lock:
                execution.pause_seconds += sub.pause_seconds
            if sub.status == "FAILED":
                raise _Failure(sub.error)
            return sub.data

        with ThreadPoolExecutor(max_workers=state["MaxConcurrency"]) as pool:
            return list(pool.map(one, items))

    def _failed(self, execution: Execution, state: dict[str, Any], failure: _Failure) -> None:
        """Retry the state, or go where its Catch says, or end the execution."""
        for number, retrier in enumerate(state.get("Retry", [])):
            if not _names(retrier["ErrorEquals"], failure.error):
                continue
            used = execution.attempts.get(number, 0)
            if used < retrier["MaxAttempts"]:
                execution.attempts[number] = used + 1
                wait = retrier["IntervalSeconds"] * retrier["BackoffRate"] ** used
                execution.pause_seconds += min(wait, retrier["MaxDelaySeconds"])
                return
            break                                   # the first retrier that names the error decides
        for catcher in state.get("Catch", []):
            if _names(catcher["ErrorEquals"], failure.error):
                said = {"Error": failure.error, "Cause": failure.cause}
                _move(execution, catcher["Next"], _put(catcher.get("ResultPath", "$"), execution.data, said))
                return
        execution.status, execution.error = "FAILED", failure.error


# --- the small language of a definition ---------------------------------------------------------------

def _look_over(states: dict[str, Any]) -> None:
    """Refuse what this interpreter does not do, and a name that leads nowhere."""
    for name, state in states.items():
        strange = set(state) - EVERYWHERE - KNOWN[state["Type"]]
        if strange:
            raise ValueError(f"state {name}: not supported here: {sorted(strange)}")
        if state["Type"] == "Task" and state["Resource"] not in (INVOKE, WAIT):
            raise ValueError(f"state {name}: resource {state['Resource']}")
        leads = [state[key] for key in ("Next", "Default") if key in state]
        leads += [rule["Next"] for rule in [*state.get("Choices", []), *state.get("Catch", [])]]
        if missing := set(leads) - set(states):
            raise ValueError(f"state {name} leads to {sorted(missing)}")
        if state["Type"] == "Map":
            _look_over(state["ItemProcessor"]["States"])


def _names(patterns: list[str], error: str) -> bool:
    return "States.ALL" in patterns or error in patterns


def _move(execution: Execution, to: str | None, data: Any) -> None:
    execution.data, execution.attempts = data, {}
    if to is None:
        execution.status = "SUCCEEDED"
    else:
        execution.state = to
        execution.path.append(to)


def _chosen(state: dict[str, Any], data: Any) -> str:
    for rule in state["Choices"]:
        if set(rule) != {"Variable", "StringEquals", "Next"}:
            raise ValueError(f"a choice this interpreter does not know: {sorted(rule)}")
        if _get(rule["Variable"], data) == rule["StringEquals"]:
            return rule["Next"]
    return state["Default"]


def _get(path: str, data: Any) -> Any:
    """``$``, ``$.a`` or ``$.a.b``. A missing name is an error, as in the service."""
    for name in path.split(".")[1:]:
        if not isinstance(data, dict) or name not in data:
            raise ValueError(f"nothing at {path}")
        data = data[name]
    return data


def _put(path: str | None, data: Any, result: Any) -> Any:
    """Where a state's result goes: ``null`` drops it, ``$`` replaces the data, ``$.a`` adds it."""
    if path is None:
        return data
    if path == "$":
        return result
    return {**copy.deepcopy(data), path.removeprefix("$."): result}


def _fill(template: Any, data: Any, context: dict[str, Any]) -> Any:
    """Parameters: a key that ends in ``.$`` takes its value from the data, or (``$$``) the context."""
    if isinstance(template, list):
        return [_fill(item, data, context) for item in template]
    if not isinstance(template, dict):
        return template
    out = {}
    for key, value in template.items():
        if key.endswith(".$"):
            source = context if value.startswith("$$") else data
            out[key[:-2]] = _get(value[1:] if value.startswith("$$") else value, source)
        else:
            out[key] = _fill(value, data, context)
    return out
