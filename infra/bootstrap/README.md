# What a person makes once

CI cannot make its own rights. So a person applies this small stack by hand, once, and again when the deploy role needs a new right
([ADR-0026](../../docs/adr/0026-prod-and-deploys-from-github.md)).

**Start reading** at `oidc.tf`, then `deploy_policy.json.tftpl`.

## The flow
1. `state.tf` makes the bucket that keeps Terraform's state of dev and prod.
2. `oidc.tf` lets GitHub sign in without a stored key: only this repository, on `main` or in the environment `prod`.
3. `oidc.tf` also makes the deploy role `aref-deploy`. The `*_policy.json.tftpl` files say what it may do, one file for each subject.
4. `boundary.json.tftpl` is the limit that every role of the product must wear. The deploy role can never remove it.
5. The outputs go into GitHub's settings, by hand.

| File | What the deploy role may do with it |
|---|---|
| `deploy_policy.json.tftpl` | make and change `aref-dev-*` and `aref-prod-*` resources |
| `release_gate_policy.json.tftpl` | ask two text models before a promote. Applied on 29 Dec 2026. The gate's document questions need no line here: `deploy_policy` and `document_index_policy` allow them |
| `document_index_policy.json.tftpl`, `guardrail_policy.json.tftpl`, `malware_scan_policy.json.tftpl`, `sales_policy.json.tftpl`, `secrets_policy.json.tftpl`, `warehouse_policy.json.tftpl` | one more part of the product each |
| `variables.tf`, `outputs.tf`, `versions.tf` | settings, results, versions |

The state of this stack stays on the owner's computer, in `terraform.tfstate`, never in git. Keep it: it is the only record.

Steps: [prod and deploys](../../docs/runbooks/prod_and_deploys.md), part A, and step 40 for the release gate.
