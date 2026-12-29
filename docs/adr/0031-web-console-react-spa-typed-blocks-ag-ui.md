# 31. What is the web console built with? A React single-page app that draws typed blocks from an AG-UI stream

**In one line:** The console becomes a React and TypeScript single-page app on the same address; the service sends typed blocks over an AG-UI stream, and the page draws them with its own components.

**Status:** decided 8 Dec 2026. Built, and on dev since 9 Dec 2026 (commit `24cfecd`); prod serves it too. Sentences below that say "not run yet" were true on 8 Dec.

## The problem
The console is about 840 lines of plain JavaScript with no build step, no typed contract with
the service, no tests and no Content-Security-Policy. Chat answers come back as text and raw
rows, so a question about ten product lines returns a wall of text, not a chart. A reviewer
sees a demo page, not a product.

## What we chose

```mermaid
flowchart LR
    A[Browser: React app, static files] --> B[CloudFront, same address]
    B --> C[S3: the app files]
    B --> D[/api: FastAPI service]
    D --> E[Chat core: checks every number]
    E --> F[Typed blocks: tile, chart, table, sources]
    F --> G[AG-UI stream: steps, then blocks]
    G --> A
```

- **A single-page app, built with Vite.** React and TypeScript, served as static files from the same S3 bucket and CloudFront. No frontend server, nothing billed while idle.
- **The service builds the screen, as typed blocks.** A block is data with a type: tile, bar chart, line chart, band chart, table, sources, working, question, approval. The page draws each with a registered component.
- **Rules pick the chart, never the model.** The shape of the checked result decides the block. The model writes only a short summary, and the checker reads it first.
- **Steps stream over AG-UI.** The page shows "route chosen, query run, checker passed" as they happen. Answer blocks are sent only after the checker passes.
- **Every address stays the same.** The site address, every `/api` route, `?q=`, `/privacy.html` and the sign-in return address do not change. New routes are added; none is removed.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Next.js exported as static files | It puts inline scripts in every page, so a strict no-inline security policy needs a new hash list on every build. Nothing behind sign-in needs server rendering. |
| The model writes the screen (OpenUI, A2UI) | The model would also write the chart's numbers. Here every number on screen must be a checked query value. |
| CopilotKit as the chat layer | A large dependency for a small, fixed set of screens. |
| Keep plain JavaScript | No typed contract, no component tests, no accessible components. |

## What it cannot do yet
- Nothing is built. The first evidence is dev, with the browser tests green.
- Prod's `/api` sits behind API Gateway, which holds a reply until it is complete. Live steps need a streaming path. It is not run yet.
- The model cannot design a new layout. A new kind of answer needs a new block, written by a person.

## Try it
```
python -m agentic_reporting.api.service --port 18080     # today's service; open /docs for the contract
```
Not run yet for the new console: `npm run build` and `npx playwright test` in `web/`.

## In short
> "The console is a React single-page app on the same CloudFront address. The service, not the model, builds each answer as typed blocks from checked results, and streams the steps over AG-UI. So the page shows charts instead of long text, and no number reaches the screen unchecked."

## New words
| Word | Meaning |
|---|---|
| single-page app | A site that loads once; after that the browser draws every screen itself |
| Vite | The tool that turns React and TypeScript source into the static files a browser loads |
| typed block | A small piece of data with a type and fixed fields, such as a bar chart with its rows |
| AG-UI | An open protocol for sending an agent's run, steps and state to a user's screen as events |
| Content-Security-Policy (CSP) | A browser rule, sent by the server, that says which scripts may run on the page |
| OpenAPI | A machine-readable description of every route and data shape of an API |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**Stack.** React 19, TypeScript in strict mode, Vite, React Router. shadcn/ui components on
Radix with Tailwind; design tokens; light and dark; target WCAG 2.2 AA. assistant-ui for the
chat thread, with our own hook that reads the AG-UI stream. A client generated from
`/openapi.json`, with TanStack Query for calls and caching; a contract change that breaks the
page fails the build. Charts: Recharts through the shadcn chart components. Source in `web/`;
build output replaces the files in `infra/site/`.

**Addresses that must not change** (links on resumes, in the README and in sent applications):

| Address | Today | After |
|---|---|---|
| Site root on CloudFront (dev and prod) | `index.html` | The app's `index.html`, same distribution, same bucket |
| `/?q=<question>` | Fills the question box | Goes to `/ask?q=<question>`, where that box now is (ADR-0053); covered by a browser test |
| `/privacy.html` | Static page (Google sign-in consent links to it) | Kept as a static file, unchanged |
| `/config.json` | Sign-in settings per environment | Kept, same keys |
| Sign-in return address | Site root | Site root; Cognito's settings do not change |
| `/api/health`, `/api/ask` | Open chat | Kept, same contract (`/api/ask/stream` is a service route only: API Gateway never routed it, so it was never a public address; the first AWS run, 9 Dec 2026, showed it) |
| `/api/me/ask`, `/api/me/threads`, `/api/me/threads/{thread}`, `/api/me/memory` | Signed-in chat | Kept, same contract |
| `/api/reports`, `/api/reports/run`, `/api/reports/{thread}`, `/api/reports/{thread}/decision` | Reports and the approval gate | Kept, same contract |

Why the site address is safe: it belongs to the CloudFront distribution, and every deploy reads
its own plan first and refuses any delete or replace (`infra/plan_guard.py`, ADR-0026). New
screens use paths under the root (`/reports`, `/forecasts`, `/ops`). A CloudFront Function on
the site behaviour sends a path with no file extension to `/index.html`; `/api/*` is a separate
behaviour and is not touched. Not a distribution-wide error page, which would also rewrite API
errors.

**Rollout, in order.** (1) Add the new routes to the service; change no old route. (2) Build
the app and ship it to dev at the same address. (3) Browser tests pass on dev: sign in, ask,
`?q=`, run a report, approve. (4) Promote to prod with the usual approval (ADR-0026). (5) Roll
back by promoting the previous release; the old files are a tagged release, not a deleted one.

**Deploy mechanics (written 8 Dec 2026; not run yet).** The site files were Terraform
`aws_s3_object` resources. Vite gives each build new file names (a hash in the name), so old
files would be planned as deletes and the plan guard would stop the deploy. So the upload moved
out of Terraform: `deploy.yml` builds `web/` once and packs `web.zip` (fixed order and dates, one
sha256); `infra/site_upload.py` uploads hashed assets first (cached a year), then the root files,
then `index.html` (no-cache), deletes nothing, and invalidates only `/` and the root files. The
release keeps `web.zip` beside the chat zip, its sha256 in `release.json`; "Promote to prod"
uploads that same file, never a rebuild. The old objects leave Terraform state through a
`removed` block with `destroy = false` (the plan shows `forget`; the guard lists and passes it).
`config.json` stays a Terraform object. Old assets are kept; pruning is a later, separate step.
Runbook: `docs/runbooks/prod_and_deploys.md`, Part F.

**Blocks (version 1).** `tile` (one number, its change), `bars` (one category, one or two
periods, sorted, at most 12 bars, the rest in the table), `line` (a time series), `band` (a
forecast with its interval), `table` (always present as the twin of a chart), `sources`
(document citations), `working` (route, SQL or graph query, ontology check, checker result),
`question` (a clarifying question with choices), `approval` (the publish gate). `summary` says
who wrote its words (8 Dec 2026): `written_by` is `model`, `code` (a template over the rows) or
`quote`; `checked` is the verdict on the words shown only, so code's text after a failed model
sentence is never labelled failed (`model_text_rejected` says it replaced one, and
`working.check.used` is false). Each block is a
Pydantic model in the service and a generated TypeScript type in the page. Every number in a
block is a query value, the same rule as `render_html/`, except `kpis` and `share` (9 Dec
2026, below). The page renders text as text; no block carries HTML.

**Chart rules (in the service, deterministic).** One number: `tile`. One category column and
one measure: `bars`. One category and two periods: `bars` with both periods and the change.
A date column and a measure: `line`. A forecast with low and high: `band`. Anything else:
`table` only. Example: "Bikes sales this year against last year, by subcategory" gives a total
`tile`, `bars` by subcategory with the change, a two-line checked summary, and the `table`.

**Headline figures and shares (9 Dec 2026).** The first deployed console showed one plain chart
in a narrow column: correct, but it did not read like an analyst's answer. So the service now
adds two blocks around the chart, both Python arithmetic on the returned rows, never the model,
and each labelled "Computed by code from the rows below":
* `kpis`: up to four tiles. Items: total, top and smallest with their share. A series: total,
  latest period with its change on the one before, peak. A split: total, latest period, top item.
* `share`: each item's part of the total (a ring), the smallest folded into "Other" past six.

Both are built only for additive measures (sales, units, counts; never a ratio, a rate, an
average, a price or a percentage) and only when every row was returned (`rows_truncated` false).
One label and one time column (e.g. sales by category by year) is now a `line` per item (3+
periods) or grouped `bars` (up to six periods), plus `kpis` and `share`; before, it was the table
alone. Bars of one measure are drawn largest first. On the page, charts, axes and tiles use a
short form (102.3M, display rounding only); the tooltip and "Show table" keep every digit. The
six series colours are a fixed order checked by the dataviz palette validator in light and dark.
A period that ends after the data does (`data_as_of`) is partial: the "latest" tile skips it, compares the last two whole periods and names the partial one (2014 holds only January). `tests/agents/sales_chat/test_blocks.py` recomputes every `kpis` total and `share` percentage.

**AG-UI events used.** `RUN_STARTED`; `STEP_STARTED` and `STEP_FINISHED` for route, retrieve,
query, check; `STATE_SNAPSHOT` carrying the blocks, sent only after the checker passes;
`RUN_FINISHED` or `RUN_ERROR`. No `TEXT_MESSAGE_CONTENT` token stream, by the rule in ADR-0029:
the checker reads the whole answer first. New route `POST /api/agui` (open) and
`POST /api/me/agui` (signed in). The approval decision stays the existing REST route.

**Streaming on prod.** Today prod's `/api` is CloudFront, then API Gateway (HTTP API), then
Lambda with the Web Adapter; API Gateway buffers the reply and stops at 30 seconds, so
`/api/ask/stream` arrives in one piece there. Plan: a Lambda function URL in response-stream
mode for the two AG-UI routes, as a second CloudFront origin on the same address, with the
same secret origin header and the service's own token check (ADR-0029). It scales to zero.
If it is not proved in dev, the page still works: the same events arrive together at the end.
Not run yet. As written (8 Dec 2026): a second function, `aref-<env>-agui`, from the same image
digest, role and environment as the service function, with the adapter in `response_stream`
mode (one mode per function, so the API Gateway function stays buffered); its URL in
`RESPONSE_STREAM` mode with AuthType `NONE`, guarded by the same `x-origin-verify` secret the
service checks; CloudFront behaviours for exactly `/api/agui` and `/api/me/agui`, before `/api/*`;
reserved concurrency 5, no provisioned concurrency (`infra/modules/app/agui.tf`).

**Measured on dev (9 Dec 2026, deploy run 10, commit `24cfecd`).**

| What | Value |
|---|---|
| Plan, and the guard's verdict | 0 to add, 5 to change, 0 to destroy: the five functions' code (`agui`, `chat`, `pipeline`, `report`, `service`). The guard passed it. Run 9 (`07a45da`, the cut-over) applied, then failed one smoke check that expected `/api/ask/stream` to be public; that route never was, and the check was removed. |
| Site upload | 11 files from `web.zip` (sha256 `58118cb9…6c1ad9`); invalidated `/`, `/index.html` and the four root files |
| `POST /api/agui` on dev, through CloudFront | In the deploy's smoke test: first event 0.78 s, first `STEP_STARTED` 0.81 s, last event 1.88 s, 13 events. Three runs from India afterwards: first event 0.08 to 0.12 s, last event 1.03 to 1.22 s. Steps arrive before the end, so it streams, not buffers. |
| CSP header | `/`: the app policy (`script-src 'self'`, `style-src 'self'`, `connect-src` = the site and the Cognito domain). `/report-frame.html`: the viewer policy (`sandbox allow-scripts; default-src 'none'; ...`). `/api/*`: none. |
| Old addresses after the cut-over | All answering (`smoke.py --site`, "old addresses" `[ok]`), so links already sent keep working |
| Browser checks on dev | In Chrome, signed out: `?q=` asks for category by year, monthly 2013, by category and a forecast all drew their blocks (tiles, line or bars, share ring, band) with no console errors. The non-blocking Playwright check failed on its own locator (four feature cards are also `<article>`); fixed by naming the answer card after its question. Signed-in checks (My chat, reports, approval) need a person to sign in. |

**Security.** A CloudFront response headers policy with `script-src 'self'`, `object-src
'none'`, `base-uri 'self'`, `frame-ancestors 'none'`, and `connect-src` limited to the site and
the Cognito domain. No inline script. Tokens in `sessionStorage` only, as today (ADR-0025).
Cognito code flow with PKCE through `oidc-client-ts`. The report preview stays in a sandboxed
frame. A lint rule forbids `dangerouslySetInnerHTML`. Lockfile pinned; Dependabot; an SBOM
(CycloneDX) per build.

**Checks in CI.** Vitest for units and block rendering; Playwright against dev (sign in, ask,
`?q=`, report run, approve); axe accessibility checks on every screen; a size budget of 250 KB
compressed for the first load (a target, not measured yet). CloudWatch RUM on the page, with
the trace id sent on each API call so a slow answer can be followed to the model call.

**Screens.** Ask (chat with history and blocks), Reports (list, preview, edit with a diff,
approve), Forecasts (chart explorer), Ops (budget and kill-switch state).

**What would change this decision.** A feature where the model must lay out screens we cannot
list ahead (open-ended dashboards): then a model-written layout format is added for those
screens only, with data still taken from checked results. Or a need for server rendering, such
as public pages that search engines must index.

**The old page is gone.** The code was removed on 29 Dec 2026; the last commit that held it is fbe6688.
**Files on 8 Dec 2026.** `infra/site/` (`index.html`, `app.js`, `web.js`, `style.css`, `privacy.html`),
`infra/modules/app/cdn.tf`, `infra/modules/app/site.tf`, `agentic_reporting/api/service.py`,
`agentic_reporting/agents/report/render_html/`. Builds on ADR-0025, ADR-0026 and ADR-0029.
</details>
