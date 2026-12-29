"""The agent service's routes (ADR-0029), one module per group; ``service.create_app`` joins them.

* ``ops``      liveness, the chat core's health, the public Operations view;
* ``chat``     every chat turn: public and signed-in, as JSON, Server-Sent Events or AG-UI;
* ``me``       your threads and memory, and the report gate;
* ``reviews``  forecast reviews by the demand-planning agent (ADR-0036);
* ``tower``    the Sales Control Tower: replays, cases, approvals, agents, quality (ADR-0053).

Every route is a top-level function. What the routes share (the chat core's one thread, the
chat app, the web gate, the verifier, the reviews) is ``service.Edge``, read from
``request.app.state``; the signed-in person comes in through ``Depends``. The request models,
the error shape and the stream machinery stay in ``service``.
"""
