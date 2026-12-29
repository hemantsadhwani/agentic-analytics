"""The agent service: one FastAPI app, one Docker image, two runtimes (ADR-0029).

    uvicorn agentic_reporting.api.service:app --port 8080        # what the image runs
    python -m agentic_reporting.api.service --port 8080          # the same, fake model, offline

    GET  /healthz                         liveness: the process is up (builds nothing)
    GET  /api/health                      the chat core's health: model, today's budget
    GET  /api/ops                         the Operations view: last 24 hours of answers (ops.py)
    GET  /api/ops/trace/{key}             one answer's trace, names and numbers only
    POST /api/ask                         {"question", "metric"?}  -> the checked answer
    POST /api/ask/stream                  the same, as Server-Sent Events (progress, then answer)
    POST /api/agui                        AG-UI RunAgentInput -> steps, then the answer as typed blocks
    POST /api/me/ask                      {"message", "thread"?}   -> your turn (signed in)
    POST /api/me/agui                     the same turn over AG-UI (signed in)
    GET  /api/me/threads | /api/me/threads/{id} | /api/me/memory
    POST /api/reports/run                 {"skill"}  -> 202, a run is queued
    GET  /api/reports | /api/reports/{thread}
    POST /api/reports/{thread}/decision   {"decision", "note"?, "edits"?}
    GET  /api/reviews[?series_id&period]  forecast reviews by the demand-planning agent (ADR-0036)
    GET  /api/reviews/{id}                one review the sales assistant knows
    POST /api/me/reviews                  {"series_id", "period", "investigation_id"?, "again"?} -> 202
    GET  /api/me/reviews[?series_id&period] | /api/me/reviews/{id}    the same, with your flags
    POST /api/me/reviews/{id}/decision    {"decision": "approve"|"decline", "comment"?}
    /api/tower/*, /api/agents, /api/quality, /api/feedback     the control tower (ADR-0053, routes/tower.py)
    GET  /docs, /openapi.json             the contract, generated from the models below

**One image, two runtimes.** The same container runs on Lambda (the AWS Lambda Web Adapter
turns each invocation into an HTTP request to uvicorn) and on ECS Fargate behind a load
balancer. Lambda suits spiky, low traffic: nothing runs, nothing is paid, while idle.
Fargate suits steady traffic and long requests: no 29-second gateway limit, and streaming.
The choice is a deployment setting, not a code change.

**What this file is.** The HTTP edge only: typed request models, the error contract, the
CloudFront secret, the token, and the route table. Every rule about questions, budgets,
threads, isolation and approvals stays where it was (``demo_api.Demo``, ``cloud_api.CloudApp``,
``web_api.Web``). The edge validates shape; the domain validates meaning.

**The chat core runs on one dedicated thread per process.** It holds SQLite handles (the
warehouse, the document index) that belong to the thread that opened them. Lambda never
runs two requests in one process, so this is the same model; on Fargate it scales with
processes and tasks, not threads. The event loop stays free for health checks and streams.

**Streaming sends progress, never tokens.** The number checker must read the whole answer
before anyone does. So the stream says "accepted", keeps the connection alive while the
agent works, then sends the checked answer in one piece.

**AG-UI (ADR-0031).** ``/api/agui`` and ``/api/me/agui`` take the protocol's ``RunAgentInput``
(the question is the last user message; ``forwardedProps.metric`` answers a clarifying
question, ``forwardedProps.thread`` continues one of your threads) and send ``RUN_STARTED``,
one ``STEP_STARTED``/``STEP_FINISHED`` pair per stage the chat core really ran (reported by
the core itself through ``progress``, as each stage starts and ends), then ONE
``STATE_SNAPSHOT`` holding the checked answer as typed blocks (``blocks.AnswerState``), then
``RUN_FINISHED``; or ``RUN_ERROR``. No ``TEXT_MESSAGE_CONTENT``: no words before the checker.

**Investigations (ADR-0035).** The two AG-UI routes, and only they, ask the core for a "why did it
change" investigation (the internal ``"investigate": True``; the buffered routes' request models
drop any such field). A page that sends ``forwardedProps.progress = "1"`` also gets live progress:
each task the investigation runs is a sub-agent (``SUBAGENT_STARTED``, then ``SUBAGENT_FINISHED``,
or ``SUBAGENT_ERROR`` when it failed), the steps inside a task carry its ``subagentRunId``, and
every state update is a ``STATE_SNAPSHOT`` with status ``working`` (the plan and the findings so
far, ``blocks.blocks_from_investigation``); the checked answer is still the last snapshot. Any
other client gets exactly the stream above. Every step and sub-agent that started is closed.

**Forecast reviews (ADR-0036).** The sales assistant is an A2A client of the demand-planning
agent, another team's agent at its own address (``demand_review``). Its rules are in ``routes/reviews.py``.
"""

from agentic_reporting.api.service.agui_input import (
    AGUI_MISSING,
    NO_USER_MESSAGE,
    forwarded_prop,
    last_user_text,
    wants_progress,
)
from agentic_reporting.api.service.agui_progress import StreamProgress
from agentic_reporting.api.service.agui_run import AguiTurn, agui_stream
from agentic_reporting.api.service.contract import (
    PERIOD,
    REVIEW_ID,
    SERIES,
    Answer,
    AskRequest,
    DecisionRequest,
    Problem,
    ReviewDecisionRequest,
    ReviewOpenRequest,
    RunRequest,
    TurnRequest,
)
from agentic_reporting.api.service.create import app, create_app
from agentic_reporting.api.service.edge import Edge, edge_of
from agentic_reporting.api.service.replies import flush_traces, reply
from agentic_reporting.api.service.sign_in import Person, person, signed_in, verified
from agentic_reporting.api.service.text_stream import answer_events

__all__ = [
    "AGUI_MISSING", "AguiTurn", "Answer", "AskRequest", "DecisionRequest", "Edge", "NO_USER_MESSAGE",
    "PERIOD", "Person", "Problem", "REVIEW_ID", "ReviewDecisionRequest", "ReviewOpenRequest",
    "RunRequest", "SERIES", "StreamProgress", "TurnRequest", "agui_stream", "answer_events", "app",
    "create_app", "edge_of", "flush_traces", "forwarded_prop", "last_user_text", "person", "reply",
    "signed_in", "verified", "wants_progress",
]
