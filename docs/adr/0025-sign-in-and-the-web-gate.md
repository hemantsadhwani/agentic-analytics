# 25. How do people sign in, and how does the report gate work on the web?

**In one line:** People sign in on Amazon's hosted sign-in page, API Gateway checks their token
before our code runs, and our code takes who they are from that token only.

## The problem
Until now, "who are you" was a name anyone could type on the command line. A web page cannot
work that way: anyone can send any request. We also need each person's chat kept apart, and
a report approved only by an approver. A report draft takes up to a minute, but the API
gives up after 30 seconds.

## What we chose

```mermaid
flowchart LR
    A[Browser] --> B[Cognito sign-in page]
    B --> A
    A --> C[API Gateway checks the token]
    C --> D[Chat Lambda: chat, memory, decisions]
    D -- starts, does not wait --> E[Report Lambda: draft to the gate]
    D --> F[DynamoDB: state and paused runs]
    E --> F
    E --> G[S3: preview and published report]
```

- **Sign-in:** a Cognito user pool. An admin creates each user; there is no self sign-up. The page uses the code flow with PKCE.
- **Since ADR-0028:** anyone may also "Continue with Google" (no role); approvers are still added by hand.
- **Who you are:** the token's `sub` claim is the user id; the `approver` group gives the role. Nothing in the request body counts.
- **Two kinds of routes:** the public `/api/ask` stays open; the new `/api/me/...` and `/api/reports...` need a token.
- **Long report runs:** the chat Lambda starts a second Lambda *asynchronously* and answers at once. The page checks every 5 seconds.
- **State on AWS:** one DynamoDB table for each user's state, one for paused report runs, and S3 for the report pages.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Check the token ourselves in Python | API Gateway does it before our code runs, and a bad token never costs a Lambda call |
| Run the report inside the API call | It takes 20 to 60 s; API Gateway stops waiting at 30 s |
| Keep tokens in localStorage | They would stay on the computer after the tab closes; sessionStorage ends with the tab |
| Managed login (the newer sign-in page) | It needs a paid plan and a style resource our Terraform version does not have |

## What it cannot do yet
- The per-minute question limit is shared by every Lambda copy, in the DynamoDB state table (ADR-0020).
- MFA can be switched on per user only with the AWS CLI; the page has no MFA set-up screen.
- Not checked yet: the sign-in page in a real browser (the live check signed in from a script).

## Try it
```
pytest -q tests/api/test_web_api.py          # sign-in claims, isolation, the report gate, offline
```
The real deploy is part E of `docs/runbooks/dev_deploy.md`. On AWS (5 Dec 2026), 19 of 19
live checks passed with real tokens: isolation, the approver role, the four-eyes rule and a
tampered token. The list is in the folded part.

## In short
> Users sign in on Cognito's hosted page with the code flow and PKCE. API Gateway's JWT
> authorizer checks every token before Lambda runs, and my code builds the user only from the
> token's claims, so a forged user field does nothing. Report drafts take up to a minute, so
> the API starts a second Lambda asynchronously, the run pauses at the gate in DynamoDB, and
> only an approver, and not the person who started it, can publish it.

## New words
| Word | Meaning |
|---|---|
| Cognito user pool | AWS's list of users who can sign in, with a hosted sign-in page |
| token (JWT) | A signed piece of text that says who you are; it cannot be changed without breaking the signature |
| claim | One fact inside a token, such as `sub` (your id) or `cognito:groups` (your groups) |
| JWT authorizer | An API Gateway check that refuses a request whose token is missing, expired or not ours |
| PKCE | A one-time secret the page keeps, so a stolen sign-in code is useless to anyone else |
| asynchronous call | Start a job and do not wait for it to finish |
| sessionStorage | Browser storage for one tab; it is emptied when the tab closes |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

### Sign-in (`infra/modules/app/auth.tf`)
| Setting | Value | Why |
|---|---|---|
| Feature plan | `LITE` | Sign-in, groups, the classic hosted page, TOTP MFA. 10,000 monthly active users free on Lite and Essentials, not only in the first year |
| Hosted page | `managed_login_version = 1` (classic) | Version 2 needs Essentials and a style per app client (`aws_cognito_managed_login_branding`); the locked provider 5.100.0 has no such resource |
| Sign-in names | user name, or e-mail (`alias_attributes = ["email"]`), not case sensitive | The page shows the user name; the id is always `sub` |
| Self sign-up | off (`allow_admin_create_user_only = true`) | No seeded accounts; an admin creates each test user. Google users are made at their first sign-in (ADR-0028) |
| Password | 12+ characters, upper, lower, number, symbol; first password expires in 3 days | |
| MFA | `OPTIONAL`, authenticator apps (TOTP) only | No SMS cost |
| App client | public (no secret), `code` flow, scopes `openid email`, callback and logout = the CloudFront URL + `/` | A browser cannot keep a secret; PKCE replaces it |
| Tokens | access and ID 60 min, refresh 12 h (the page does not keep the refresh token) | |
| Group | `approver` | Members get the `approver` role (`identity.ROLES`) |
| Deletion protection | off in dev (`force_destroy = true`), on otherwise | dev is destroyed after each check |

### The token check (API Gateway JWT authorizer)
- Identity source `$request.header.Authorization`; the page sends `Bearer <access token>`.
  API Gateway accepts the token with or without `Bearer`.
- Issuer `https://cognito-idp.ap-south-1.amazonaws.com/<pool id>`; audience = the app client id.
  A Cognito access token has no `aud` claim; API Gateway then checks `client_id`.
- API Gateway checks the signature (keys from the issuer), `iss`, `aud`/`client_id`, `exp`,
  `nbf`, `iat`. Claims reach Lambda in `requestContext.authorizer.jwt.claims`, **as strings**:
  the groups list arrives as `"[approver analyst]"`.
- CloudFront forwards `Authorization`: the `/api/*` behaviour uses the managed origin request
  policy *AllViewerExceptHostHeader* (all viewer headers) with caching disabled.

### Who you are (`identity.user_from_claims`)
- `token_use` must be `access` (an ID token has the same issuer and audience; the gateway alone cannot tell them apart).
- `user_id` = `sub`, which must be a valid user id; else HTTP 401.
- Roles = the groups that are known roles. Group shapes accepted: a list, `"[a b]"`, a JSON list, `"a,b"`. Anything garbled gives no role.
- `name` = the `username` claim, for display only.
- Defence in depth: the Lambda also checks `iss` and `client_id` against `AUTH_ISSUER` and `AUTH_CLIENT_ID`.
- The CloudFront secret header is still checked first, on every route.

### The routes (`agentic_reporting/api/web_api.py`, served by the chat Lambda)
| Route | What it does | Errors |
|---|---|---|
| `POST /api/me/ask` `{message, thread?}` | `session.ask_as`; returns the answer, thread, turn, `read_as`, rewrites | 400 bad input, 503 kill switch |
| `GET /api/me/threads` | your threads, newest first | |
| `GET /api/me/threads/{id}` | one of your threads | 404, the same for someone else's id and a made-up one |
| `GET /api/me/memory` | saved terms, default scope, the "what do you remember" text | |
| `POST /api/reports/run` `{skill}` | caps, a `report_run` row, async invoke; 202 | 400 unknown skill, 429 cap, 502 invoke failed, 503 kill switch |
| `GET /api/reports` | the newest 50 runs, and the list of skills | |
| `GET /api/reports/{thread}` | the row, the checker summary, the page (published report, else preview) | 404 |
| `POST /api/reports/{thread}/decision` `{decision, note?}` | `approval.decide` with the token's user | 400, 403 (`NotAllowed`, with the reason), 404, 409 not paused |

**Who may start a report run: anyone signed in.** Starting publishes nothing; it costs a few
model calls, capped at 3 runs per user and 20 for the team per UTC day. Only an approver can
publish. With the four-eyes rule (on in the cloud, `REPORT_FOUR_EYES=1`), the person who
started a run may reject it but not approve it.

### The report Lambda (`aref-dev-report`, `web_api.report_worker`)
- API Gateway's integration timeout is 30 s at most; a report draft takes about 20 to 60 s.
  So `POST /api/reports/run` invokes the report Lambda with `InvocationType=Event`: AWS queues
  the call and answers 202 at once.
- The event holds only the thread id. The worker reads the skill and `started_by` from the
  row the API wrote, so no caller can choose "who".
- Runs the graph to the gate with Bedrock (`LLM_PROVIDER=bedrock-converse`); it refuses to
  run with the fake model. Caps per run: 20 model calls, $0.05.
- Timeout 300 s, 1 GB. One retry on failure (`maximum_retry_attempts = 1`); the retry continues
  from the last checkpoint, because every step is saved (`durability="sync"`).
- At the gate it writes the preview page and a summary (sections, numbers checked,
  unverified, model calls, dollars) to the row. Status: `queued` → `running` → `paused`
  (or `failed` / `stopped`) → `approved` / `rejected`.
- A decision makes no model call (render and publish only), so it runs in the chat Lambda.

### Where things are stored
| What | Where | Owner / key |
|---|---|---|
| Threads, turns, memory, preferences, per-user limits | DynamoDB `aref-dev-state` (pk, sk, TTL `expires`) | `u:<sub>` |
| Report run rows, report caps, audit rows | the same table | `org` |
| Paused runs (checkpoints) | DynamoDB `aref-dev-checkpoints` (PK, SK; the shape of `DynamoDBSaver`) | thread |
| Preview pages | S3 `s3://aref-dev-artifacts-<account>/reports/previews/<thread>.html` | |
| Published reports | `.../reports/reports/<skill>/<thread>.md` and `.html` | |

The `report_run` row exists because the DynamoDB checkpointer cannot list threads (ADR-0024).

### IAM, least privilege
| Role | DynamoDB | S3 | Other |
|---|---|---|---|
| chat (added policy `web-gate`) | state: Get, Put, Update, Query, Delete; checkpoints: Get, Put, Query, BatchGet, BatchWrite | `reports/*`: Get, Put | `lambda:InvokeFunction` on the report Lambda only |
| report (new role) | state: Get, Put, Update, Query; checkpoints: the same five | `reports/*`: Get, Put; the forecast store: Get; the bucket: List | Bedrock `InvokeModel` on the chat model only; its own log group |

### The page (`infra/site/web.js`)
The React console replaced it (ADR-0031). The code was removed on 29 Dec 2026; the last commit that held it is fbe6688.

- Code flow with PKCE: a 48-byte random verifier, its SHA-256 as `code_challenge` (S256), a
  random `state` checked on return. The code is swapped at `/oauth2/token`, which answers any
  origin (`Access-Control-Allow-Origin: *`).
- Tokens in `sessionStorage`, never `localStorage`. The refresh token is not kept.
- Sign-in settings come from `/config.json`, written by Terraform (public values only).
- The approve button shows only for the `approver` group; the server checks again.
- Report pages show in an iframe with `sandbox="allow-scripts"`: its scripts run in their own
  origin and cannot read the page's tokens.
- Signed-out visitors get the same public page as before.

### Limits we accept for dev
- Per-minute limit: a fixed window in the DynamoDB state table (`RATE_LIMIT=dynamodb://<state table>`), shared by every Lambda copy. A burst across two windows can pass up to 2 x the limit.
- Signed-in questions are not counted in the public daily budget. Each user has their own: 50 questions
  and $0.50 a day. Since 23 Dec 2026 all signed-in users together also have one: 500 questions and $1.00 a
  day (`chat_limits.py`), because anybody with a Google account can sign in (ADR-0028).
- "You asked before" suggestions are off in the cloud (`embedder=None`): they would add an embedding call per question.

### Tests
`tests/api/test_web_api.py` (40 tests): claim shapes, 401 for no token or an ID token, the origin
secret, routing before the public `/ask`, chat isolation through the handler, a forged
`user` field, memory per user, the full report flow with a stub invoker (403 for no role,
403 four-eyes, publish by another approver, audit names the token's users), caps, a failed
invoke, the kill switch, the worker refusing the fake model, the gate surviving between two
DynamoDB checkpointers, the async invoke call, and Terraform's table shapes matching the
Python ones.

### What happened on AWS (5 Dec 2026, dev in Mumbai)
**Apply.** The plan showed 26 to add, 4 to change, 0 to destroy: 24 for sign-in and the web
gate, 2 for the MLflow App's role (runbook part D). The first apply stopped after creating 14
resources, with "Provider produced inconsistent final plan" on five resources: three site
files, `web.js` and the report Lambda. The cause was not investigated. A second `plan` (12 to
add, 4 to change) and `apply` finished cleanly.

**After apply.** `curl /api/me/threads` with no token gave `{"message":"Unauthorized"} 401`.
The smoke test passed all checks (model cost $0.000607).

**Two test users,** made by an admin: asha (group `approver`) and ravi (no role). Their
passwords were set as permanent with `admin-set-user-password`, so the "change the password
at first sign-in" step was not exercised. The passwords are kept outside the repo.

**The live check: 19 of 19 passed.** Real access tokens (sign-in by SRP from a script), then
the live CloudFront address:

| # | Who | What | Result |
|---|---|---|---|
| 1 | ravi | "What were internet sales in Canada in 2013?" | answered, 1,085,632.6, $0.00014 |
| 2 | ravi | "and France?" | "Read as: What were internet sales in France in 2013?", 1,578,511.8 |
| 3 | ravi | "remember that MB38 means Mountain-200 Black, 38" | saved |
| 4 | ravi | his memory | lists the term MB38 |
| 5 | ravi | his thread list | one thread, 3 turns |
| 6 | asha | ravi's thread id | 404 "No such thread among your threads" |
| 7 | asha | her thread list | empty |
| 8 | signed in | the reports list | two skills: monthly-business-review, quarterly-business-review |
| 9 | ravi | start a monthly run | 202 queued |
| 10 | ravi | the run after 57 s | paused at the gate: 7 sections, 52 numbers checked, 2 flagged unverified ("332,627.8 thousand", "272,044.5 thousand", territories section), 10 model calls, $0.0036, preview page 46,843 bytes |
| 11 | ravi (no role) | approve | 403 "does not have the 'approver' role. Nothing was published or recorded." |
| 12 | asha | approve ravi's run | approved; written to `reports/monthly-business-review/<thread>.html` |
| 13 | signed in | open the published page | served |
| 14 | approver | approve the same run again | 409, not paused |
| 15-16 | asha | start her own run | paused after 52 s |
| 17 | asha | approve her own run | 403, four-eyes rule |
| 18 | asha | reject her own run | rejected |
| 19 | - | a tampered token | 401 |

**Risks we listed before the apply that did not happen:** the Lambda runtime's boto3 was new
enough for `langgraph-checkpoint-aws`; CloudFront did forward the `Authorization` header;
`cognito:groups` was read correctly.

**Not checked yet:** the sign-in page in a real browser (the hosted page and the PKCE
redirect); the audit rows read back with the CLI; API throttling with several users at once.

### Sources (checked 5 Dec 2026)
- API Gateway JWT authorizers: docs.aws.amazon.com/apigateway/latest/developerguide/http-api-jwt-authorizer.html
- Payload 2.0 event: docs.aws.amazon.com/apigateway/latest/developerguide/http-api-develop-integrations-lambda.html
- Groups claim as `"[Group2 Group1]"` in an HTTP API event: a community walkthrough (codementor.io); not in the AWS docs, so the parser accepts every shape.
- Cognito feature plans and pricing: docs.aws.amazon.com/cognito/latest/developerguide/cognito-sign-in-feature-plans.html, aws.amazon.com/cognito/pricing
- Token, authorize endpoints and the access token: docs.aws.amazon.com/cognito/latest/developerguide/token-endpoint.html, authorization-endpoint.html, amazon-cognito-user-pools-using-the-access-token.html
- CloudFront and the Authorization header: docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/add-origin-custom-headers.html

</details>
