"""What the front door does with a request that passed sign-in: open a review, or sign one.

**Opening** (``execute`` with no task yet). The single data part must be a ``ReviewRequest``,
else the task is REJECTED with ``Refusal(bad_request)`` and nothing of the request is echoed.
Then, in this order:

1. claim the message, the series and month, and a place under today's cap, and store the task
   as SUBMITTED, in ONE conditional write (``ReviewStore.create``): a repeated ``messageId``,
   a review of the same series and month that is still RUNNING, or a full day is refused as
   REJECTED (``duplicate`` with the existing ``review_id``, or ``daily_cap``). A finished
   review does not stand in the way: the month can be reviewed again. A review that still
   WAITS for a demand planner is replaced: it is set CANCELED in the same write as the new
   task, so the planner is never asked to sign two reviews of one month. The control tower replaces
   none: a review that waits is its answer too (``duplicate``);
2. hand the task to the worker (``dispatch``: an asynchronous Lambda invoke in the cloud);
3. only then hand the stored task to the SDK.

Why this order. With ``returnImmediately`` the SDK answers as soon as the first Task event is
queued, and a Lambda freezes when the answer is sent: anything ``execute`` did after that
event would never run. So every side effect happens before the event. The task is stored
before the hand-off, so the worker can never start on a task that does not exist yet. If the
hand-off fails, the task is set FAILED with a plain message, and the request still answers.

**Signing** (a message that names a task). The executor never runs for it:
``ReviewRequestHandler`` does the whole sign-off itself, as ONE conditional write.

1. It reads the task and checks the decision against that read (``check_decision``): the
   review must be waiting for a decision, the signer a demand planner who did not ask for it,
   the part one valid ``PlannerDecision``. A refusal is an A2A error (JSON-RPC -32004 / -32600
   / -32602, HTTP 400 / 404) and nothing is written.
2. ``ReviewStore.change`` re-reads the task, re-checks the same rules on THAT read, fills
   ``sign_off`` in the verdict artifact, sets COMPLETED, and writes only if nobody wrote in
   between. Signed and completed together, or not at all.

Why not in ``execute``, with the SDK's own events. Filling the artifact and completing the
task would be two events, so two writes: a Lambda frozen or stopped between them leaves a
review that is signed but not finished, which a second planner could sign again. And any
error raised in ``execute`` makes the SDK mark the task FAILED, which would destroy a review
because of a bad request. One write in the handler has neither problem: two planners who sign
at the same instant get one winner, and the other is told the review is finished.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from a2a.auth.user import User
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.context import ServerCallContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import DefaultServerCallContextBuilder
from a2a.server.tasks import TaskUpdater
from a2a.types import Message, Task, TaskState, TaskStatus
from a2a.utils.errors import (
    InternalError,
    InvalidParamsError,
    InvalidRequestError,
    TaskNotFoundError,
    UnsupportedOperationError,
)

from demand_agent.contracts import (
    CONTRACT_VERSION,
    TOWER,
    PlannerDecision,
    Refusal,
    ReviewRequest,
    SignOff,
)
from demand_agent.door import SCOPE_KEY, Caller
from demand_agent.events import log, short_error
from demand_agent.parts import agent_message, metadata, parse, verdict_artifact, verdict_of
from demand_agent.taskstore import TERMINAL, Claims, Conflict, ReviewStore, message_key

S = TaskState
SECRET_HEADERS = frozenset({"authorization", "x-user-authorization", "cookie"})
STATE_WORDS = {S.TASK_STATE_SUBMITTED: "submitted", S.TASK_STATE_WORKING: "being worked on",
               S.TASK_STATE_INPUT_REQUIRED: "waiting for a decision",
               S.TASK_STATE_COMPLETED: "completed", S.TASK_STATE_REJECTED: "rejected",
               S.TASK_STATE_FAILED: "failed", S.TASK_STATE_CANCELED: "canceled"}
BAD_REQUEST = ("The request must be one data part, a forecast review request: kind, version, "
               "series_id, period (YYYY-MM) and trace_id, and nothing else.")
BAD_DECISION = ("A decision is one data part: kind planner_decision, version 1, decision approve "
                "or decline, and a comment of at most 300 characters.")
HANDOFF_FAILED = "The review could not be started. Nothing was computed; ask again later."
SIGN_RACE = "The review changed while it was being signed. Read it and, if it still waits, sign again."
DECIDED = {"approve": "Approved by a demand planner.", "decline": "Declined by a demand planner."}

Dispatch = Callable[[str, str], None]          # (task id, trace id); raises if not handed off


class CallerUser(User):
    def __init__(self, caller: Caller) -> None:
        self.caller = caller

    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def user_name(self) -> str:
        return self.caller.user or self.caller.agent


class ReviewContextBuilder(DefaultServerCallContextBuilder):
    """The SDK's call context, with the door's ``Caller`` and without the credentials.

    The SDK copies every request header into the context; the two tokens (and any cookie) are
    dropped here, so nothing downstream can store or log them."""

    def build(self, request: Any) -> ServerCallContext:
        ctx = super().build(request)
        ctx.state["headers"] = {k: v for k, v in ctx.state.get("headers", {}).items()
                                if k.lower() not in SECRET_HEADERS}
        caller = request.scope.get(SCOPE_KEY)
        ctx.state["caller"] = caller
        if isinstance(caller, Caller):
            ctx.user = CallerUser(caller)
        return ctx


def caller_of(ctx: ServerCallContext) -> Caller | None:
    c = ctx.state.get("caller")
    return c if isinstance(c, Caller) else None


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def check_decision(task: Task | None, message: Message, caller: Caller | None) -> PlannerDecision:
    """A decision may be delivered only to a review waiting for one, by a demand planner who
    did not ask for it, as one valid ``PlannerDecision``. Raises the A2A error otherwise."""
    if task is None:
        raise TaskNotFoundError
    state = task.status.state
    if state != S.TASK_STATE_INPUT_REQUIRED:
        when = "is finished" if state in TERMINAL else "is not waiting for a decision yet"
        raise UnsupportedOperationError(
            message=f"This review {when}: it is {STATE_WORDS.get(state, 'in another state')}.")
    if caller is None or caller.user is None or not caller.planner:
        raise InvalidRequestError(message="Only a signed-in demand planner may sign a review.")
    if metadata(task).get("requestedBy") == caller.user:
        raise InvalidRequestError(message="The person who asked for a review may not sign it.")
    decision = parse(PlannerDecision, message)
    if not isinstance(decision, PlannerDecision) or verdict_of(task) is None:
        raise InvalidParamsError(message=BAD_DECISION)
    return decision


def signed(task: Task, decision: PlannerDecision, caller: Caller, message: Message) -> Task | None:
    """The review as it is once signed: ``sign_off`` filled in the verdict, the planner's message
    in the history, COMPLETED. None if THIS read of the task may not be signed by this caller
    (the rules of ``check_decision`` again, because the task may have changed since)."""
    verdict = verdict_of(task)
    if (task.status.state != S.TASK_STATE_INPUT_REQUIRED or verdict is None or caller.user is None
            or not caller.planner or metadata(task).get("requestedBy") == caller.user):
        return None
    done = Task()
    done.CopyFrom(task)
    del done.artifacts[:]
    done.artifacts.append(verdict_artifact(verdict.model_copy(update={"sign_off": SignOff(
        decision=decision.decision, by=caller.user, comment=decision.comment, at=now_iso())})))
    done.history.append(message)                # one typed part, checked above; never a token
    done.status.CopyFrom(TaskStatus(state=S.TASK_STATE_COMPLETED))
    done.status.message.CopyFrom(agent_message(task.id, task.context_id,
                                               text=DECIDED[decision.decision]))
    done.status.timestamp.FromDatetime(datetime.now(UTC))
    return done


class ReviewRequestHandler(DefaultRequestHandler):
    """The SDK's handler, with the sign-off done here, before the SDK starts anything.

    A message that names a task is a planner's decision and nothing else (this agent has no
    other follow-up). It is checked and written in one conditional write (the module
    docstring says why), and the stored task is the answer. The executor does not run."""

    def __init__(self, *args: Any, store: ReviewStore, check_decisions: bool = True,
                 **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.store, self.check_decisions = store, check_decisions

    async def on_message_send(self, params: Any, context: ServerCallContext) -> Any:
        if self.check_decisions and params.message.task_id:
            return self.sign(params.message, caller_of(context))
        return await super().on_message_send(params, context)

    def sign(self, message: Message, caller: Caller | None) -> Task:
        for _ in range(2):                      # a second look if the task changed under us
            task = self.store.load(message.task_id)
            decision = check_decision(task, message, caller)        # raises the A2A error
            assert task is not None and caller is not None          # check_decision saw to both
            done = self.store.change(
                task.id, lambda t, d=decision: signed(t, d, caller, message))
            if done is not None:
                log("signed", metadata(done).get("traceId"), done.id, decision=decision.decision)
                return done
        raise InternalError(message=SIGN_RACE)


class ReviewExecutor(AgentExecutor):
    def __init__(self, store: ReviewStore, dispatch: Dispatch, daily_cap: int) -> None:
        self.store, self.dispatch, self.daily_cap = store, dispatch, daily_cap

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        if context.current_task is None:
            await event_queue.enqueue_event(self.open(context))
        else:
            # Not reached: the handler answers every message that names a task itself. If it
            # ever is, hand back the task as it stands. The SDK keeps the stored one and writes
            # nothing; raising here would make it mark the review FAILED.
            log("unexpected_follow_up", metadata(context.current_task).get("traceId"),
                context.task_id)
            await event_queue.enqueue_event(context.current_task)

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        # Reached only when this process still holds the task (local mode); in the cloud the
        # SDK writes CANCELED to the store itself. Either way the worker's next write is refused.
        up = TaskUpdater(event_queue, context.task_id, context.context_id)
        await up.cancel(agent_message(context.task_id, context.context_id,
                                      text="Canceled by the caller."))

    # --- opening -----------------------------------------------------------------------------
    def _task(self, context: RequestContext, state: int, md: dict[str, Any],
              message: Message | None = None, history: list[Message] | None = None) -> Task:
        task = Task(id=context.task_id, context_id=context.context_id,
                    status=TaskStatus(state=state), history=history or [])
        if message is not None:
            task.status.message.CopyFrom(message)
        task.status.timestamp.FromDatetime(datetime.now(UTC))
        task.metadata.update(md)
        return task

    def _refuse(self, context: RequestContext, refusal: Refusal, md: dict[str, Any]) -> Task:
        log("rejected", md.get("traceId"), context.task_id, code=refusal.code,
            review_id=refusal.review_id)
        return self._task(context, S.TASK_STATE_REJECTED, md,
                          agent_message(context.task_id, context.context_id, data=refusal))

    def _waits(self, task_id: str) -> bool:
        """Whether this review waits for a demand planner."""
        task = self.store.load(task_id)
        return task is not None and task.status.state == S.TASK_STATE_INPUT_REQUIRED

    def _read_that_one(self, held: Conflict) -> str:
        """Why nothing new was opened, in words: another review is the answer."""
        if held.kind == "message":
            return "This message was already received; read the review it opened."
        now = "waiting for a demand planner" if held.task_id and self._waits(held.task_id) else "running"
        return f"A review of this series and month is {now}; read it."

    def open(self, context: RequestContext) -> Task:
        """The task to hand the SDK (see the module docstring for the order)."""
        caller = caller_of(context.call_context)
        base = {"contractVersion": CONTRACT_VERSION}
        req = parse(ReviewRequest, context.message)
        if not isinstance(req, ReviewRequest) or caller is None or caller.user is None:
            return self._refuse(context, Refusal(code="bad_request", message=BAD_REQUEST), base)
        md = {"traceId": req.trace_id, "seriesId": req.series_id, "period": req.period,
              "requestedBy": caller.user, **base}
        # The store's clock, not a second one: "today" for the cap is the day of the write.
        day = datetime.fromtimestamp(self.store.clock(), UTC).strftime("%Y-%m-%d")
        claims = Claims(message=message_key(context.message.message_id),
                        open=f"{req.series_id}#{req.period}", day=day, cap=self.daily_cap)
        task = self._task(context, S.TASK_STATE_SUBMITTED, md, history=[context.message])
        replaced = None
        try:
            try:
                self.store.create(task, claims)
            except Conflict as first:
                # Another review holds this series and month. Ask once more, naming it: the
                # store refuses again if it is running (a stalled one is failed by that read,
                # and then gives way), replaces it if it waits for a planner, and takes its
                # claim if it is finished (taskstore: takeover). All in one write.
                if first.kind != "open" or not first.task_id:
                    raise
                if caller.user == TOWER and self._waits(first.task_id):
                    raise
                replaced = self.store.create(task, claims, replace=first.task_id)
        except Conflict as c:
            if c.kind == "cap":
                return self._refuse(context, Refusal(
                    code="daily_cap", message=f"Today's {self.daily_cap} reviews are used up. Ask "
                                              "again tomorrow (UTC)."), md)
            return self._refuse(context, Refusal(code="duplicate", message=self._read_that_one(c),
                                                 review_id=c.task_id), md)
        log("opened", req.trace_id, task.id, series=req.series_id, period=req.period,
            replaced=replaced)
        try:
            self.dispatch(task.id, req.trace_id)
            log("dispatched", req.trace_id, task.id)
        except Exception as exc:  # noqa: BLE001  the request must still answer
            log("dispatch_failed", req.trace_id, task.id, error=short_error(exc))
            failed = Task()
            failed.CopyFrom(task)
            failed.status.CopyFrom(TaskStatus(state=S.TASK_STATE_FAILED))
            failed.status.message.CopyFrom(agent_message(task.id, task.context_id,
                                                         text=HANDOFF_FAILED))
            failed.status.timestamp.FromDatetime(datetime.now(UTC))
            self.store.move(failed)
        return self.store.load(task.id) or task
