"""The two calls this product makes to Step Functions: start a job, and answer its task token.

Both can be repeated. A job's id is its execution's name, so a second start of the same job starts
nothing (Standard workflows, StartExecution). A token can be answered once; a late or second answer
is refused by the service and says ``False`` here.
"""

from __future__ import annotations

import json
from typing import Any

from agentic_reporting.long_investigation.records import Job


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

    def answer(self, token: str, job: Job) -> bool:
        """Wake the job that waits with ``token``. The answer carries no decision: the job reads the
        decision from the store, where it was checked. False: nothing waits with this token now."""
        gone = (self.client.exceptions.TaskTimedOut, self.client.exceptions.TaskDoesNotExist,
                self.client.exceptions.InvalidToken)
        try:
            self.client.send_task_success(taskToken=token, output=input_of(job))
            return True
        except gone:
            return False
