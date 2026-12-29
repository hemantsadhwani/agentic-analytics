"""The demand-planning agent: a separately deployed agent that reviews a forecast (ADR-0036).

It owns forecasting. Another agent reaches it over A2A, signs in, and asks for one thing:
"review this series for this month". It reads its own store, re-tests every model, writes a
verdict in code, and ends the task by that verdict: one that asks for a model review waits
for the agent's own demand planner; any other the agent completes itself.

This package may import ``forecasting`` (its own domain) and six shared platform modules of
``agentic_reporting`` (token verification, identity parsing, the model gateway, the tracing
set-up: both agents emit standard OpenTelemetry spans, ADR-0037; the JSON line writer, so
that log and span lines from parallel threads never merge; and the prompt loader). It imports
nothing else from the sales assistant, and the sales assistant imports nothing from here:
``tests/demand_agent/test_demand_boundary.py`` holds both lines.
"""
