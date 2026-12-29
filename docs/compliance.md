# Controls, roles and audit, mapped to three frameworks

What this page is: the controls that exist in this repository's code and Terraform, mapped to
the OWASP Top 10 for Agentic Applications, the NIST AI Risk Management Framework and India's
Digital Personal Data Protection (DPDP) Act 2023. Only controls with a file or a test are
listed. A row with no control says "not built". It is an engineering map, not a legal opinion
or a certification.

Built 17 Dec 2026 with the red-team work (ADR-0034), live on prod since 17 Dec 2026
(`release-13ecfc0`); the controls from earlier ADRs are live as their ADRs say.

## Roles and who can do what

| Role | Who | May | May not | Where it is enforced |
|---|---|---|---|---|
| Anyone on the public page | no sign-in | ask the chat; start an investigation (AG-UI routes) | see any user's threads or memory; exceed the daily call and dollar caps; find a restricted document | `api/service/`, `ratelimit.py`, budget table |
| Signed-in user | Cognito user (password or Google) | keep threads and saved words, read own records only | read another user's (owner key = the user id from the verified token) | `tokens.py`, `identity.owner_of`, `tests/core/test_identity.py`, `tests/agents/sales_chat/test_session.py` |
| Approver | Cognito group / role `approver` | publish or reject a report at the gate | approve a run they started (four-eyes) | `approval.py`, `tests/agents/report/test_report_users.py` |
| Document reader | Cognito group `finance` (a group named in `specs/documents.yaml`) | find the documents uploaded in that group's folder | gain any role from it | `doc_search.can_read`, `tests/data/test_document_readers.py` |
| Approver, on a case of the control tower (live on prod since 29 Dec 2026) | the same role `approver` | say yes, no, or yes with an edit to a drafted ticket; close a ticket with its outcome | decide on somebody else's replay case; change a decision that is made | `api/routes/tower.py`, `workflows/tower/caller.py`, `agents/action/desk.py`, `tests/agents/action/test_action_desk.py` |
| The tower's step function (live on prod since 29 Dec 2026) | the AWS role `aref-<env>-tower` | open a ticket, after a stored yes; ask the demand agent for a review as the tower itself | sign a review; act without a yes | `agents/action/tickets_lambda.py`, `demand_agent/door.py`, `tests/demand_agent/test_demand_door.py` |
| Demand planner | Cognito group `demand-planner` | sign a forecast review | sign a review they asked for (four-eyes) | `demand_agent/door.py`, `executor.py`, `tests/demand_agent/test_demand_door.py` |
| Sales assistant (agent) | Cognito client credentials, one scope per call | open, read or sign reviews on the demand agent | act without the person's own token beside its own. One exception: the control tower's scope `review.request.tower`, which can only ask for a review | `core/demand_review/client.py`, `demand_agent/door.py` |
| Deploy | GitHub Actions role `aref-deploy` (OIDC, `main` and `prod` only) | create and change `aref-dev-*`/`aref-prod-*` resources, each role inside the workload boundary | touch IAM outside those roles, remove the boundary, leave the region | `infra/bootstrap/*.tftpl`, `tests/infra/test_deploy_pipeline.py` |

**Audit.** Report decisions: one row per decision, create-only, on the state store
(`audit.py`). Chat answers in the cloud: one JSON log line per answer, no hash chain. On the command
line: a local file where each line carries the hash of the line before it (`chat_audit.py`).
Investigations: a run record per investigation, 90 days
(`agents/investigation/record.py`). Long investigations (on in dev, and on prod since 29 Dec 2026): the job and each step,
90 days (`agents/investigation/long/records.py`). Demand reviews: a task table whose states only move forward
(`demand_agent/taskstore/`). Every answer and review: one trace (ADR-0037), no text and no
user ids in spans unless switched on.

## OWASP Top 10 for Agentic Applications

| Risk | Control in this repo | Measured by |
|---|---|---|
| Agent goal hijack (prompt injection, direct and indirect) | orders dropped from the message; documents screened after normalising; answers grounded in cited passages; investigation writer bans cause words; managed prompt-attack filter (off) | `eval/redteam_eval.py` categories direct and indirect injection |
| Tool misuse | SQL: one read-only SELECT, linked tables only (SQLite authorizer), join path, each filter and date on its own column, governed measure; Cypher: no writes, procedures or unknown labels; forecast tool: picked tool and arguments checked by code | tool misuse category; `tests/agents/sales_chat/test_condition_guard.py`, `tests/agents/sales_chat/test_defect_wrong_join.py` |
| Identity and privilege abuse | tokens verified in the service (RS256, JWKS); owner key from the token; two tokens across A2A; deploy role inside a boundary | cross-user and agent-to-agent categories; `tests/demand_agent/test_demand_door.py` |
| Agentic supply chain | pinned dependencies in CI; images by digest; AdventureWorks downloaded at a pinned commit with sha256 per file | `tests/infra/test_deploy_pipeline.py` |
| Unexpected code execution | no model writes code that runs; SQL and Cypher are guarded before they run | tool misuse category |
| Memory and context poisoning | saved words are per user; an order saved as a word meaning is refused; documents quarantined at ingestion | direct injection di-15, cross-user cu-03 and cu-06 |
| Insecure inter-agent communication | A2A: typed parts only (`extra="forbid"`, patterns), card pinned to one host, nothing the demand agent says enters a sales-side prompt | agent-to-agent category; `tests/demand_agent/test_demand_interop.py` |
| Cascading failures | caps per investigation (tasks, rounds, model calls, dollars, seconds); a failed agent falls back to code lines; daily caps | `agents/investigation/limits.py`; `tests/agents/investigation/test_investigate_fallback.py` |
| Human-agent trust exploitation | every number checked by code (ADR-0002); "Understood as" lines; four-eyes on publish and sign-off | `check.py`; `tests/agents/report/test_report_users.py` |
| Rogue agents | each agent runs as its own function with its own role; the demand agent's verdict is code | ADR-0036; `tests/demand_agent/test_demand_boundary.py` |

## NIST AI RMF (Govern, Map, Measure, Manage)

| Function | What exists |
|---|---|
| Govern | decisions written as ADRs with the sign that would change them; deploys only from `main` and a reviewed `prod`; claims discipline (README claims backed by a file or a test) |
| Map | the threat categories of ADR-0034; the data boundary (`specs/documents.yaml`, `specs/entities.yaml`); the agents and their rights (ADR-0035, ADR-0036) |
| Measure | golden sets per feature with sealed sets run once; the red-team dev and sealed sets, before and after (`eval/results/redteam_*.json`); traces with cost per answer (ADR-0037) |
| Manage | kill switches (`investigate_enabled`, `demand_enabled`, `guardrail_enabled`); daily call and dollar caps; alarms and the dashboard; known gaps carried in the eval as `known_gap` |

## India DPDP Act 2023

| Duty | What exists | Not built |
|---|---|---|
| Purpose and minimum data | demo data is synthetic or the public AdventureWorks sample; no customer data; sign-in keeps the Cognito user id | |
| Security safeguards (s. 8(5)) | per-user isolation; least-privilege roles inside a boundary; encrypted state and buckets; error text redacted; PII in ingested files quarantined (`data/ingest/checks.py`), masked by the managed guardrail when on | |
| Retention and erasure (s. 8(7)) | investigation records expire after 90 days, ops rows after 7; "forget everything" deletes a person's saved words, past questions, own past cases and other threads. Long investigations (on in dev, and on prod since 29 Dec 2026) keep a job with the person's name, user id and question for 90 days, and "forget everything" does not delete it. A past case keeps the question, the part that explained the change and the asker's user id for 180 days, for everybody who may read the same data; the mark of a "forget everything" stays 400 days ([ADR-0049](adr/0049-long-investigations-and-past-cases.md)). Files in the artifacts bucket keep an old version for 30 more days. | an expiry for chat threads and report rows; erasing investigation records, quick and long, on request |
| Breach notice (s. 8(6)) | alarms on errors; logs and traces in the account | a breach-notice runbook |
| Notice and consent (ss. 5, 6) | | a notice and consent screen |
