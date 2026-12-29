"""One task to its result: the right specialist, timed."""

from __future__ import annotations

import time

from agentic_reporting.agents.investigation.agents.document_search import documents
from agentic_reporting.agents.investigation.agents.forecast_check import forecast
from agentic_reporting.agents.investigation.agents.relations import relationships
from agentic_reporting.agents.investigation.agents.sales_analyst import sales
from agentic_reporting.agents.investigation.run import Run
from agentic_reporting.agents.investigation.tasks import Result, Task


def execute(run: Run, task: Task) -> Result:
    """Run one task with its specialist and note how long it took."""
    t0 = time.perf_counter()
    fn = {"sales": sales, "forecast": forecast, "documents": documents,
          "relationships": relationships}[task.agent]
    res: Result = fn(run, task)
    res.ms = int((time.perf_counter() - t0) * 1000)
    return res
