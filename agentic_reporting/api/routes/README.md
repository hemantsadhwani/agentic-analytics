# The routes

One file for each group of addresses. A route holds no logic of its own.

| File | Addresses | Who may call |
|---|---|---|
| `chat.py` | `/api/ask`, its stream, `/api/agui`; the same under `/api/me/` | anyone; signed in for `/api/me/` |
| `me.py` | `/api/me/threads`, `/api/me/memory`, and `/api/reports*`: the report runs and their decision | signed in; a decision needs an approver |
| `long.py` | `/api/me/long*` and `/api/me/cases*`: long investigations and past cases | signed in |
| `reviews.py` | `/api/reviews*`, `/api/me/reviews*`: forecast reviews by the demand agent | reading: anyone; asking: signed in; signing: a demand planner |
| `ops.py` | `/healthz`, `/api/health`, `/api/ops*` | anyone |
| `tower.py` | `/api/tower/*`, `/api/agents`, `/api/quality`, `/api/feedback` | see below |
| `tower_models.py` | What a caller sends to `tower.py` | |

## The tower's routes
- A visitor may start a replay, and sees only the replay cases of the own browser tab (header `x-visitor-session`).
- Decisions, dismissals, a ticket's outcome and the warm-up need an approver.
- Approvals and the audit trail need a sign-in.
- What the routes give back is in `../../workflows/tower/views.py` and `../../core/quality_views.py`.

## To add a route
1. Add a function to the file of its group, with typed input and output.
2. API Gateway has no catch-all for the tower: name the address in `infra/modules/app/tower.tf` too. A test compares both lists.
3. Update the page's types: in `web/`, `npm run gen`. CI fails when they are out of date.
