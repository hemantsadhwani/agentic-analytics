# web: the console (ADR-0031)

A React 19 + TypeScript single-page app, built with Vite into static files for the site's S3
bucket and CloudFront address. The service builds each answer as **typed blocks**
(`agentic_reporting/agents/sales_chat/blocks/`) and streams its steps over **AG-UI**. The page draws the blocks
with its own components. It never computes a number and never renders HTML from the service.

Live on dev since 9 Dec 2026 (commit `24cfecd`). `deploy.yml` builds it once into `web.zip`,
which goes in the release, and `infra/site_upload.py` uploads it: assets, then root files, then
`index.html`, and nothing is deleted. Promote uploads that same `web.zip` to prod; it is never
rebuilt. The page before this one (`infra/site/`) is in git history, last at commit fbe6688.

## Commands

```
npm ci                      # dependencies from the committed lockfile
npm run dev                 # http://localhost:5173; /api and /config.json proxied to the dev site
npm run build               # tsc --noEmit, vite build, then the dist/index.html CSP check
npm run preview             # serves dist/ on :4173 with the strict CSP header
npm run lint                # ESLint; forbids dangerouslySetInnerHTML and innerHTML
npx tsc --noEmit            # types: app, tests and configs
npx vitest run              # unit and component tests (jsdom)
npx playwright test         # builds, previews, then browser tests with /api mocked
npm run gen                 # dump both contracts from the Python service, then regenerate the types
npm run gen:check           # fails if a generated file differs from a fresh generation
```

`npm run dev` sends Ask to the real dev site (`https://d1u48d0s5pms0q.cloudfront.net`), so each
question there uses a little of its daily model budget. Signed-in flows cannot finish locally:
Cognito returns only to the CloudFront address.

Against a real site, never by default:
`BASE_URL=https://d1u48d0s5pms0q.cloudfront.net npx playwright test --project=real`.

## Generated types (nobody writes API types by hand)

| Source | Dumped to | Generated |
|---|---|---|
| FastAPI `create_app(...).openapi()` | `openapi.json` | `src/api/schema.d.ts` (openapi-typescript) |
| `python -m agentic_reporting.agents.sales_chat.blocks --schema` | `blocks.schema.json` | `src/blocks/types.ts` (json-schema-to-typescript) |

`npm run dump` uses `$PYTHON`, else `../../.venv-ar`, else `python` on PATH. `gen-blocks.mjs`
changes the schema in one way only. Each block's `type` (its discriminator) is marked required.
Pydantic writes defaulted fields as optional, but the service always sends `type`.
`gen:check` always regenerates the TypeScript from the committed JSON. It re-dumps the JSON
too when Python is found; add `--strict` to fail when Python is missing.

Some routes do not declare their 200 response model: `/api/health`, `/api/me/threads*`,
`/api/me/memory` and `/api/reports*`. For those the generated type is `unknown`, and
`src/api/views.ts` reads each one field by field with a type check. Once the service declares
these models, those readers can be removed.

## Layout

```
src/agui/        run.ts (POST RunAgentInput, read SSE, fold events), useAgui.ts, sse.ts,
                 compat.ts (fallback to /api/ask, /api/me/ask), mock.ts (replay recorded events)
src/blocks/      types.ts (generated), model.ts, BlockList.tsx (registry + table twin),
                 AnswerView.tsx (steps, status, blocks), alt.ts (text alternatives),
                 format.ts (separators and signs only), components/ (one per block type; charts.tsx is lazy)
src/api/         schema.d.ts (generated), client.ts (openapi-fetch + token middleware),
                 queries.ts (TanStack Query), views.ts (readers for undeclared responses),
                 answer.ts (how a tower screen asks: as the right person, and patiently on a 429),
                 tower.ts (the control tower, one function per route), visitor.ts (a visitor's session)
src/words.ts     the plain words for every code the service sends about cases, tickets, decisions and agents
src/oversight/   the parts of Approvals, Agents and Quality, and the thumbs (its README lists them)
src/auth/        oidc.ts (oidc-client-ts settings for Cognito), AuthProvider.tsx
src/tower/       the case on screen: the one drawing, the live board, the approval (its README says where to start)
src/screens/     ControlRoom (/), Cases, CasePage, Approvals, Agents, Ops, Quality, Ask;
                 then Investigate, Chat (+ ChatThread on assistant-ui), Reports, LongInvestigations
src/fixtures/    answer fixtures (real dev answer shapes) and their AG-UI event lists; tower/ is
                 GENERATED from the Python records (python -m eval.tower_fixtures); towerPath.ts cuts
                 one case back to any earlier step
tests/e2e/       Playwright: ask, signed-in, a11y (axe, light and dark), screenshots, real/;
                 tower_path (the demo path) and tower_screenshots (the path into screenshots/final/, every
                 other state into screenshots/tower/)
public/          privacy.html + its style.css, report-frame.html (the report viewer), favicon.svg
```

## What is mocked

- **Vitest:** `fetch` is replaced with `src/agui/mock.ts`, which replays recorded AG-UI event
  lists. It can split them into arbitrary chunks, cut them mid-event (a dropped connection) or
  end them with a network error. The fixtures in `src/fixtures/answers.ts` copy real dev answers.
  The by-category bars, the by-year line, the Canada tile and the refusal are real. In the
  five-product compare, only the first row is real.
- **A wide font too:** `npm run e2e` runs every test twice: with this computer's own font, and in the project
  `wide-font` with letters as wide as on Linux (`tests/e2e/wide_font.ts`). CI runs `mocked` only, on Linux.
- **Playwright:** the app is the real build, served by `vite preview` with the strict CSP. The
  browser intercepts `/config.json` and `/api/*` (`tests/e2e/mock.ts`). Signed-in tests put a
  fake access token in sessionStorage. That token is for display only, because the service is
  mocked too. No test reaches Cognito or AWS.

## Rules this page keeps

- **No computed numbers.** The page does no arithmetic. Headline tiles and share rings
  (`kpis`, `share`) are computed by the service's code from the returned rows, and say so.
  Tables, tooltips and text alternatives show every digit sent. Chart labels and value-axis
  ticks use a short form (`formatCompact`: 94.6M), and each tick carries `data-scale`. A test
  checks each fixture: every number on screen, in SVG text and in aria-labels, must be one the
  block carries or its short form. Axis ticks are the one exception.
- **Text is text.** No HTML is injected, and the ESLint rule enforces it.
- **Every chart has a table twin** behind "Show table" and a text alternative (`role="img"`
  plus `aria-label` listing the values). Colours were checked for colour-blind readers; legends,
  labels, arrows and signs carry the meaning as well.
- **CSP, app:** `dist/index.html` has no inline script, handler or style. `scripts/check-dist.mjs`
  checks every `dist/*.html` and runs inside `npm run build`. With `script-src 'self'; style-src 'self'`
  enforced, the app itself logs no violation across every chart form, the chat and reports.
  React, Recharts and Radix set styles through the CSSOM (`element.style`), which CSP allows.
  The shadcn chart component was changed so it no longer injects a `<style>` element.
- **The report frame.** A report is a page made by `agentic_reporting/agents/report/render_html/`: one document with an inline
  `<style>` and one inline `<script>` (tooltips). It has no `style=""` attributes, images,
  fonts or links.
  - The console frames `public/report-frame.html` by URL with `sandbox="allow-scripts"`, an opaque
    origin (never `allow-same-origin`).
  - The viewer posts `aref.report-frame.ready`. The console answers with
    `{type: "aref.report-frame.html", html}`, sent only to that frame's window and only after
    `ready`. A reload sends `ready` again and gets the report again.
  - The viewer accepts a message only from `window.parent` and only in that shape. It then
    writes the report as its own document.
  - The viewer's inline bootstrap is the one inline script in the build. `check-dist.mjs`
    exempts exactly that file.
  - The viewer path has its own policy: `sandbox allow-scripts; default-src 'none'; style-src
    'unsafe-inline'; script-src 'unsafe-inline'; img-src data:`. `vite preview` sends that on
    `/report-frame.html` and the app policy everywhere else (`cspSplit()` in `vite.config.ts`),
    so the browser tests exercise the real split.
  - **It can be tighter.** A probe with a real report passed on: `img-src data:` dropped (no
    report draws an image) and `base-uri 'none'; form-action 'none'; frame-ancestors 'self'`
    added (`default-src` does not cover those three).
- **`/style.css`:** `public/privacy.html` links `style.css`, so `public/style.css` stays: it is
  the old page's file, unchanged. Without it the privacy page would lose its styling.
