# 29. How is the agent served? FastAPI in one image, run on Lambda or ECS Fargate

> The first chat function, `aref-<env>-chat` (a zip), is named below. The code was removed on 29 Dec 2026; the last commit that held it is fbe6688.

**In one line:** The agent is a FastAPI service in one Docker image; the same image runs on Lambda for spiky traffic and on ECS Fargate for steady traffic and long requests.

## The problem
The chat API was a hand-written router inside one Lambda function. It had no typed contract,
no published schema and no way to run anywhere but Lambda, where API Gateway stops every
request at 29 seconds and cannot stream. A company needs one service it can run where its
traffic fits, with a contract other teams can read.

## What we chose

```mermaid
flowchart LR
    A[CloudFront, secret header] --> B[API Gateway + Lambda Web Adapter]
    A --> C[Load balancer + ECS Fargate]
    B --> D[One image: FastAPI on uvicorn]
    C --> D
    D --> E[Chat core: checks every number]
    E --> F[Bedrock models, DynamoDB, S3]
```

- **FastAPI is the HTTP edge only.** Typed request models, one error shape, an OpenAPI contract at `/docs`. Every business rule stays in the chat core and the web gate.
- **One image, two runtimes.** On Lambda, the Lambda Web Adapter turns each call into an HTTP request to uvicorn. On Fargate, a load balancer calls the same uvicorn. A setting, not a code change.
- **The service checks the token itself,** with Cognito's public keys, on every runtime. On Lambda that is a second check after the gateway; on Fargate it is the only one.
- **The chat core runs on one thread per process.** It holds SQLite handles. Scale with processes and tasks, the way Lambda scales with instances.
- **Streaming sends progress, never tokens.** The checker must read the whole answer first. The stream says "accepted", keeps the line open, then sends the checked answer.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Keep the hand-written Lambda router | No contract, no schema, tied to one runtime |
| Mangum (an adapter inside the handler) | The entry point differs per runtime; the Web Adapter runs the image unchanged |
| Fargate only, always on | Pays for idle hours; the public site has spiky, low traffic |
| Stream tokens as the model writes | A wrong number would reach the reader before the checker saw it |

## Where it runs
Dev's `/api` runs the image since 7 Dec 2026 (`b2e180c`); prod's since the same day, when `release-b2e180c`
was promoted (ADR-0026): the same digest, never rebuilt ([evidence](../evidence/service_on_ecs.md)).

## What it cannot do yet
- On Fargate the tasks sit in public subnets with a public IP, to avoid a NAT gateway for an evidence run. Production uses private subnets and VPC endpoints.

## Try it
```
python -m agentic_reporting.service --port 18080     # fake model, then open /docs
pytest -q tests/test_service.py
```

## In short
> "The agent is a FastAPI service in one Docker image. FastAPI owns the contract; the domain owns the rules. The same image runs on Lambda when traffic is spiky and on ECS Fargate when it is steady or requests run long, and it verifies every token itself, so it is safe behind either."

## New words
| Word | Meaning |
|---|---|
| FastAPI | A Python web framework: typed routes, automatic request checks and an OpenAPI page |
| uvicorn | The server process that runs a FastAPI app |
| Docker image | The app and everything it needs, packed to run the same anywhere |
| Lambda Web Adapter | An AWS add-on that lets an ordinary web server run inside Lambda |
| ECS Fargate | AWS runs your containers; you never manage the machines |
| OpenAPI | A standard description of every route, its inputs and outputs |
| Server-Sent Events | A response that stays open and sends messages as they happen |
| JWKS | The public keys that prove a sign-in token is real |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**Files.** `agentic_reporting/service.py` (the app), `agentic_reporting/tokens.py` (token check),
`tests/test_service.py` (20 tests), `infra/service/Dockerfile`, `infra/service/buildspec.yml`,
`infra/service/requirements.txt` (69 pinned arm64 wheels, `infra/linux_deps.py service --check --write`),
`infra/package_service_source.py`, `infra/service_evidence/` (the Fargate stack).

**Routes.** `GET /healthz` (liveness, builds nothing), `GET /api/health`, `POST /api/ask`,
`POST /api/ask/stream`, the eight signed-in routes of ADR-0025, `/docs`, `/openapi.json`.

**Guards, in order.** CloudFront secret header `x-origin-verify` (403) → POST needs a
`content-length` (411) of at most 4096 bytes (413) → request model (400, `{"error",
"message"}`) → token (401) → the chat core's own checks (kill switch 503, input 400,
budget 429). Unknown route or wrong method: 404.

**Token check.** RS256 only; `iss` = the user pool; `client_id` = the app client;
`token_use` = `access`; `exp`, `iat`, `iss`, `sub`, `token_use` required; 30 s leeway; keys
from `<issuer>/.well-known/jwks.json`, cached one hour. Tested: valid token in; ID token,
other client, other issuer, expired, wrong key, `alg: none`, garbage and no token all 401.

**Parity.** `test_same_answer_as_the_lambda_handler`: one question through `demo_api.route`
and through FastAPI gives the same JSON (latency aside).

**Image.** `python:3.12-slim-trixie` (ECR Public mirror; OS security updates applied at build; bookworm scanned 17 HIGH base-OS findings), Lambda Web Adapter 0.9.1 in
`/opt/extensions`, non-root uid 10001, `HEALTHCHECK` on `/healthz`, uvicorn keep-alive 75 s
(longer than the load balancer's 60 s idle timeout). `app/` holds exactly the chat zip's
files, made by the same functions (`build_chat_lambda.copy_code`, `build_index`). CodeBuild
starts the image and checks `/healthz` and the OpenAPI paths before it pushes.

**Fargate stack.** Own VPC 10.40.0.0/16 (never the default VPC); ALB admits only CloudFront's
origin-facing prefix list, and its listener answers 403 unless the secret header matches;
the secret comes from Secrets Manager; task role = the dev chat Lambda's rights plus its own
budget table; deployment circuit breaker with rollback; ECR tags immutable.

**Evidence (7 Dec 2026, `docs/evidence/service_on_ecs.md`).** The image ran on one Fargate task
(arm64, 1 vCPU, 2 GB) behind ALB + CloudFront, serving dev's state with Gemma 3 12B on Bedrock:
healthy in 32 s; a SQL question answered in 3.2 s for $0.00031; the stream sent `accepted`
then the checked answer 0.9 s later; no token and an unsigned token both 401; the ALB was
unreachable except through CloudFront. The same forecast questions gave the same outcome on
Fargate and on the live Lambda. Image scan: 4 HIGH, all in `util-linux` (base OS, no fix yet),
none in the Python dependencies. The stack was destroyed after the run.

**Live on Lambda (7 Dec 2026).** `deploy.yml` builds the image once per content change
(`package_service_source.py --index-from` the chat zip: the same index, no second Titan call),
creates `aref-dev-service` beside the zip function and moves the API Gateway integration to it
(`infra/modules/app/service.tf`; no delete, so the plan guard passes; switching back is one
variable). Dev's smoke test then requires FastAPI to have answered (`X-Request-Id`). The release
tags the image `release-<sha7>`; "Promote to prod" gives prod that digest. Measured on dev: 4 of 4
smoke questions, cold start 0.95 s init after 21 minutes idle; the first start after the deploy
hit the 10 s init limit once (first pull of the image) and still answered inside 29 s.

</details>
