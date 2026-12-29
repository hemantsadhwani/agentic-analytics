# One environment

Every AWS resource of dev, or of prod. Both call this module with other values. Names start with `aref-<env>`.
Many parts have a switch. Off, the file creates nothing. Two differ: `demand_enabled` and `investigate_enabled` only stop the calls, and the resources stay.

## Start reading here
1. `variables.tf` and the other `variables_*.tf`: what an environment may change.
2. `service.tf`: the function that answers `/api`. `cdn.tf`: the one web address in front of it.
3. `tower.tf`: how one part looks from start to end: function, rights, state machine, trigger, alarm.

## The flow of a request
1. The browser opens one address (`cdn.tf`). Page files come from S3 (`site.tf`).
2. `/api` goes to API Gateway (`api.tf`, `web.tf`), and live answers go to a function with its own address (`agui.tf`).
3. The service (`service.tf`) checks the token (`auth.tf`) and calls the models.
4. Records go to DynamoDB, and files to S3 (`artifacts.tf`).
5. Alarms ring when a part fails (`alarms.tf`, `observability.tf`).

## The files
| File | What it makes | Switch |
|---|---|---|
| `api.tf`, `service.tf`, `agui.tf`, `web.tf` | The API, the service, the live stream, signed-in routes and tables | |
| `cdn.tf`, `site.tf` | The web address and the page's bucket | |
| `auth.tf`, `secrets.tf` | Sign-in; one secret in Secrets Manager | `auth_enabled`, `secrets_manager_enabled` |
| `boundary.tf`, `capacity.tf`, `backup.tf` | The limit every role wears, the size of the environment, the backup model | |
| `tower.tf`, `tower.asl.json.tftpl`, `tower_retry.json` | The control tower, its steps and its retries | `control_tower_enabled` |
| `tickets.tf` | The tickets server | `tickets_enabled` |
| `improvement.tf`, `improvement.asl.json.tftpl` | The improvement team's weekly run | `improvement_enabled` |
| `feedback.tf` | The nightly feedback file | with sign-in |
| `demand.tf` | The demand agent | `demand_enabled` |
| `investigate.tf`; `long_investigation.tf` and its steps | Investigations, quick and long | `investigate_enabled`, `long_investigations_enabled` |
| `reader.tf`, `graph.tf`, `doc_index.tf`, `guardrail.tf` | Rights for the question reader, the graph and the document index; the guardrail | |
| `ingest.tf`, `screening.tf` | Uploaded documents, and their screening | `ingest_enabled`, `document_screening_enabled` |
| `sales.tf`, `warehouse.tf` | The sales pipeline and the warehouse | `sales_pipeline_enabled`, `sales_warehouse` |
| `pipeline.tf`, `mcp.tf`, `mlflow.tf`, `artifacts.tf` | The forecast job, its MCP server, the training record, the main bucket | |
| `alarms.tf`, `observability.tf`, `dashboard.tf` | Alarms, traces, the dashboard | |
| `moved.tf`, `versions.tf`, `variables*.tf`, `outputs*.tf` | Renames, versions, settings, results | |
| `tests/` | Tests against a stand-in for AWS: `terraform test`, offline | |

The control tower, the tickets server and the feedback file are on dev and live on prod since 29 Dec 2026. The improvement team is on dev only.
