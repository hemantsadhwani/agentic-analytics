"""Long investigations: a "why did it change" question that runs as a job (ADR-0049).

    question -> desk.start -> Step Functions -> steps.run_step, one short Lambda per step -> the answer

The quick investigation (``agentic_reporting.agents.investigation``) answers inside one request. This
package runs the same agents, checker and writer as a job that survives a crash:

* ``rules``     the limits of one job (``skills/investigate-a-change/long.yaml``) (the switch
                is ``agentic_reporting.core.switches``: it is asked before anything here is loaded);
* ``records``   what is stored about a job, who may write what, and when it is gone;
* ``ledger``    each step's result, kept once under its own id, and its dollars, counted once;
* ``access``    who may read the data NOW, asked again at every step;
* ``data``      the job's own copy of the data, so new data never disturbs it;
* ``codec``     tasks and results as JSON;
* ``bench``     what a step needs, and how it gets the investigation back between steps;
* ``choose``    the next tasks; ``judge``: what is new, and whether the goal is reached;
* ``forget``    "forget everything": a mark with the time, and the rows of the past cases;
* ``steps``     what every step asks first, and which one runs; ``step``: one step at work;
* ``rounds``    start, choose, test, check, save; ``answer``: write, keep, fail;
* ``handler``   the Lambda; ``wiring``: the parts put together from the environment;
* ``cases``     past cases: saved, found by meaning, readable only by who may read their data;
* ``question``  reads a "why" question by code, as the chat does;
* ``desk``      start, read, stop: what the API calls; ``views``: what the page gets.

Off unless ``LONG_INVESTIGATIONS=1``: then no route, no record and no call exists, and the service
loads nothing of this package when it starts. Two parts are also used while it is off: ``forget``,
when a person asks "what do you remember?" or "forget everything", and ``ledger`` (with ``records``),
by the steps of the control tower (``agentic_reporting.workflows.tower``).
"""
