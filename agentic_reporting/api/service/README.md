# The agent service: the web address in front of the product

One FastAPI app takes every request of the web page, checks its shape and who sent it, hands it to the
code that knows the rules, and sends the answer back. It holds no rule about questions, budgets, threads
or approvals. The text at the top of `__init__.py` lists every address and is also the text of `/docs`
([ADR-0029](../../../docs/adr/0029-agent-service-fastapi-one-image-two-runtimes.md)).

Three words used everywhere here:
- **Edge:** this layer, the first code a request meets.
- **Server-sent events:** one reply that stays open and sends short messages as they happen.
- **AG-UI:** a public standard for those messages: run started, step started, state, run finished.

## Start reading here
1. `create.py`: `create_app`, which joins everything into one app.
2. `edge.py`: `Edge`, the few things every route shares.
3. `agui_run.py`: `agui_events`, one question from start to finish over AG-UI.

## The flow
1. `middleware.py` checks the CloudFront secret and the size of the body, and logs one line.
2. A route in `../routes/` reads the request into a model from `contract.py`.
3. `sign_in.py` turns the token into a user, on the routes that need one.
4. The route runs the work on the chat core's own thread (`Edge.on_core`).
5. The answer goes back as JSON (`replies.py`), as plain events (`text_stream.py`) or over AG-UI (`agui_run.py`).

## The files
| File | What it is |
|---|---|
| `create.py` | `create_app`, and `app`, the one uvicorn runs |
| `contract.py` | What a request may hold, and what an answer and an error look like |
| `edge.py` | What the routes share: the chat app, the web gate, the reviews, the core's thread |
| `middleware.py` | The CloudFront secret, the size limit, the access log |
| `sign_in.py` | Who is asking: the token checked, then the user |
| `replies.py` | JSON, one event, and every error in one shape |
| `text_stream.py` | The public chat as plain server-sent events |
| `agui_run.py` | One AG-UI run: real steps, then the checked answer as blocks |
| `agui_progress.py` | What the core reports while it works, as AG-UI events |
| `agui_input.py` | What an AG-UI request holds |
| `agui_protocol.py` | The AG-UI package's own types, or None when it is not installed |
| `__main__.py` | Runs the service on this machine with the fake model |

**A change to `contract.py`** changes the web page's types. A docstring on a class there counts as a change: it
is part of the published schema (`web/openapi.json`). That is why two classes there have none.
