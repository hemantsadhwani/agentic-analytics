# The web edge

Every address the page calls, and who may call it. No agent logic is in here: a route checks the caller and the shape, asks one
function, and turns the result into HTTP. One Docker image serves it, on AWS Lambda or on ECS Fargate
([ADR-0029](../../docs/adr/0029-agent-service-fastapi-one-image-two-runtimes.md)).

## Start reading here
1. [`service/`](service/README.md): the FastAPI app. `service/create.py` joins the routes.
2. [`routes/`](routes/README.md): one file for each group of addresses.
3. `web_api.py`: the rules for a signed-in person.

## The flow
1. A request comes in. A signed-in route reads the token, and `../core/tokens.py` verifies it inside the service.
2. The route calls the product: `demo_api.py` for the public chat, `web_api.py` for a signed-in person, `../workflows/tower/` for cases.
3. The limits are checked first: questions, dollars, and the kill switch.
4. A chat answer goes back as JSON, or live over AG-UI, an open protocol for showing an agent's steps as they happen.
5. An error has one shape, in plain words, without details from inside.

## The files
| File | What it is |
|---|---|
| [`service/`](service/README.md) | The app: request models, the error shape, the streams, the switches |
| `demo_api.py` | The public chat: one question in, one checked answer out, under the day's budget |
| `cloud_api.py` | The same on AWS: finds the data, the forecast store and the graph |
| `web_api.py` | A signed-in person's chat, memory and reports, and the approver's gate |
| [`routes/`](routes/README.md) | The addresses, by group |

The API's full description is made from the code: `/docs` on a running service, and `web/openapi.json`.
