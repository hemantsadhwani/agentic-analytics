# Evidence: the agent service on ECS Fargate (ADR-0029), 7 Dec 2026

One image, `224348101366.dkr.ecr.ap-south-1.amazonaws.com/aref-svc-service:52dc2dd-0028f02492`
(linux/arm64, built by CodeBuild from `infra/service/Dockerfile`), run as one Fargate task
(1 vCPU, 2 GB, ARM64) behind an ALB and CloudFront, serving the **dev** environment's state
(stack `infra/service_evidence/`, applied, evidenced, then destroyed the same morning).
Model: Gemma 3 12B on Bedrock, ap-south-1. Everything below is copied from the run.

## The way in

| Check | Result |
|---|---|
| `GET /healthz` via CloudFront | `{"ok":true}`, 200, 0.23 s |
| `GET /api/health` | 200: model `bedrock-converse/google.gemma-3-12b-it`, its own budget (100 calls, $0.50), forecast store `s3://aref-dev-artifacts-…/forecast/forecast_store.sqlite` |
| `GET /docs`, `/openapi.json` | 200; "agentic-analytics agent service", 12 paths |
| The ALB called directly, no CloudFront | no connection (the security group admits only CloudFront's origin-facing prefix list; the listener would answer 403 without the secret header anyway) |
| ALB target health | `healthy` on `/healthz`; ECS reached steady state in 32 s |

## The product, through FastAPI

| Request | Result |
|---|---|
| `POST /api/ask` "What were internet sales in Canada in 2013?" | `answered`, route `sql`: "Canada: Internet sales (USD) 1,085,632.6." 200 in 3.24 s, $0.00031 |
| `POST /api/ask/stream` "What were total sales in 2012?" | `event: accepted` at 18.352, `event: answer` at 19.238 (0.9 s): "Total sales (USD) 34,036,116.7." |
| `POST /api/ask` "What is the forecast for Bikes next month?" | `refused`, route `forecast`, tool `get_forecast`: the model passed `territory: 'category'`; the tool-call check refused it (see below) |
| `GET /api/me/threads`, no token | 401 `not_signed_in` ("no token") |
| `GET /api/me/threads`, unsigned token (`alg: none`) | 401 ("token not valid") |
| `POST /api/ask` `{"question": 5}` | 400 `bad_request` ("question: Input should be a valid string") |
| `POST /api/ask`, 5,000-byte body | 413 `too_large` |

## Same image, same behaviour as the live Lambda

The same two forecast questions, asked of the Fargate task and of the dev site's live Lambda
(the zip and the old router), gave the same outcome: Gemma 3 12B filled the `territory`
argument with a value the question never gave (`'category'`, `'All Regions'`), and the
deterministic tool-call check refused both, on both runtimes. The FastAPI edge changed
nothing about the product. (This refusal is a model-quality finding about the live site,
not about this change: forecast questions without a territory are refused today.)

## Logs (CloudWatch `/ecs/aref-svc`)

One JSON line per request from the service, and one per answer from the chat core, e.g.
`{"event": "http", "id": "c591f744b567", "method": "POST", "path": "/api/ask", "status": 200, "latency_ms": 3145}`
and `{"event": "ask", "status": "answered", "route": "sql", "cost_usd": 0.0003103, "latency_ms": 3139, ...}`.
No IP address, no token, no body.

## The image scan (ECR basic scanning)

| Base | HIGH | MEDIUM | LOW | Where |
|---|---|---|---|---|
| `python:3.12-slim-bookworm` (first build) | 17 | 23 | 6 | all in base OS packages: glibc, krb5, pam, sqlite3, util-linux, zlib |
| `python:3.12-slim-trixie` + `apt-get upgrade` (the run above) | 4 | 2 | 0 | all 4 HIGH in `util-linux` (no Debian fix yet; the service never calls it) |

None in the Python dependencies (69 pinned wheels). For production: Amazon Inspector enhanced
scanning on push, and a smaller base (distroless) to drop `util-linux` altogether.

## Cost and teardown

Build: two CodeBuild runs on `BUILD_GENERAL1_SMALL` ARM (about 4 minutes each). Run: one
Fargate task, ALB and CloudFront for under an hour. Bedrock: under $0.001 for every question
above. The stack was destroyed after this record (`terraform destroy`, 37 resources).
