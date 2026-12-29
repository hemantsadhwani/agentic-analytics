# Evidence: the agent service on ECS Fargate and on the live Lambda (ADR-0029), 7 Dec 2026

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

## Live on Lambda: dev's /api runs the same image (7 Dec 2026, afternoon)

Deployed by GitHub Actions, never by hand: commit `9ae649b` made the repository `aref-dev-service`
and the build project `aref-dev-service-image` (the API stayed on the zip); commit `b2e180c` built
the image in CodeBuild (the build starts it and checks `/healthz` before it pushes), created the
function `aref-dev-service` (`package_type = Image`, arm64, 1 GB, same role and environment as the
zip function) and moved the API Gateway integration to it. The zip function was kept then. The code was
removed on 29 Dec 2026; the last commit that held it is fbe6688.

| Check | Result |
|---|---|
| Release | `release-b2e180c`: `aref-dev-service@sha256:54901b52acb5…`, 115 MB; `release.json` names it as `service_image_uri` |
| API Gateway integration | `function:aref-dev-service` |
| Who answers | every `/api` response carries the service's `X-Request-Id`; the zip function never sends one (`smoke.py --expect-service`) |
| Smoke test, dev (CI, then again by hand) | 4 of 4: company total (SQL, 1.1 s), two periods (SQL, 1.7 s), forecast for Bikes in Germany (MCP tool, 1.8 s), knowledge graph (Neptune, 1.7 s); $0.00066 for all four |
| `GET /api/me/threads`, no token | 401 (the gateway's JWT check; the service checks the token again) |
| `POST /api/ask` `{"question": 5}` | 400 `bad_request` from the FastAPI request model |
| Cold start after 21 minutes idle | init 0.95 s (uvicorn up, `/healthz` ready); `/api/health` 2.3 s end to end; the next question 1.7 s |
| First start after the deploy | once: init hit Lambda's 10 s limit (the new image's first pull), Lambda re-ran init in 1.1 s and answered in about 21 s, inside the 29 s limit. Not seen again |
| Image scan | 4 HIGH, 2 MEDIUM: the same base-OS findings as the Fargate run, none in the Python packages |
| Logs | `/aws/lambda/aref-dev-service`: one JSON line per request (`event: http`) and one per answer (`event: ask`) |

Prod gets this image only through "Promote to prod" (ADR-0026): promote resolves the release tag
in `aref-dev-service`, checks the digest equals `release.json`, and prod's function runs that digest.

## Live on prod: the same image, promoted (7 Dec 2026)

`release-b2e180c` was promoted by Hemant (run `47769498017`, typed `promote`, required reviewer).
The plan added prod's service function and its permission; nothing was destroyed.

| Check | Result |
|---|---|
| API Gateway integration, prod | `function:aref-prod-service` (moved two minutes into the run) |
| Image prod runs | `aref-dev-service@sha256:54901b52acb5…`: the digest dev ran and `release.json` names, pulled from dev's repository; nothing rebuilt |
| Smoke test, prod, `--expect-service` | 4 of 4: company total (SQL, 1.8 s), two periods (SQL, 1.8 s), forecast for Bikes in Germany (MCP tool, 2.9 s), knowledge graph (Neptune, 2.2 s); $0.00066 for all four |
| Run | green in 3 min 30 s |

The zip function `aref-prod-chat` is kept, as in dev.
