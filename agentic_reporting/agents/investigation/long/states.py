"""The one call this product makes to Step Functions: start a job.

It can be repeated. A job's id is its execution's name, so a second start of the same job starts
nothing (Standard workflows, StartExecution).
"""

from __future__ import annotations

import json
from typing import Any

from agentic_reporting.agents.investigation.long.records import Job


def input_of(job: Job) -> str:
    """The execution's whole input: ids only. Everything else is read from the store."""
    return json.dumps({"job": job.id, "owner": job.owner}, sort_keys=True)


class StepFunctions:
    def __init__(self, arn: str, client: Any = None) -> None:
        self.arn, self._client = arn, client

    @property
    def client(self) -> Any:
        if self._client is None:
            import boto3
            self._client = boto3.client("stepfunctions")
        return self._client

    def launch(self, job: Job) -> None:
        try:
            self.client.start_execution(stateMachineArn=self.arn, name=job.id, input=input_of(job))
        except self.client.exceptions.ExecutionAlreadyExists:
            return                      # it ran and ended: nothing to start
