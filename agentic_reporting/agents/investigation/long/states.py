"""The one call this product makes to Step Functions: start an execution of one state machine.

It can be repeated. An execution's name is the id of its work, so a second start of the same work starts
nothing (Standard workflows, StartExecution).
"""

from __future__ import annotations

import json
from typing import Any

from agentic_reporting.agents.investigation.long.records import Job


class StepFunctions:
    """One state machine, by its ARN."""

    def __init__(self, arn: str, client: Any = None) -> None:
        self.arn, self._client = arn, client

    @property
    def client(self) -> Any:
        """The AWS client, made when it is first needed."""
        if self._client is None:
            import boto3
            self._client = boto3.client("stepfunctions")
        return self._client

    def launch(self, job: Job) -> None:
        """Start a long investigation. Its input holds ids only: the rest is read from the store."""
        self.start(job.id, {"job": job.id, "owner": job.owner})

    def start(self, name: str, data: dict[str, Any]) -> None:
        """Start the execution ``name`` with ``data``, or nothing when there was one of that name."""
        try:
            self.client.start_execution(stateMachineArn=self.arn, name=name,
                                        input=json.dumps(data, sort_keys=True))
        except self.client.exceptions.ExecutionAlreadyExists:
            return
