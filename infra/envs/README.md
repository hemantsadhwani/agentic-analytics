# The two environments

`dev/` and `prod/` call the same module, [`../modules/app/`](../modules/app/README.md), with different values. Each keeps its own state in S3.

| File | What it is |
|---|---|
| `main.tf` | The call of the module |
| `variables.tf` and `variables_*.tf` | The switches, each with one line that says what "off" means |
| `outputs*.tf` | Names and addresses that the runbooks and the workflows read |

**What differs today (29 Dec 2026).** These parts are on in dev and off on prod: long investigations, the sales pipeline and the warehouse, the
control tower, the tickets server and the improvement team. The last three are on dev since 29 Dec 2026.
On prod, GitHub variables switch them on, so a switch is a promote of the same release ([the order](../../docs/runbooks/prod_and_deploys.md), part H).

A push to `main` changes dev, and a promote changes prod ([the runbook](../../docs/runbooks/prod_and_deploys.md)). Do not run `terraform apply` here by hand,
unless a runbook says so.
