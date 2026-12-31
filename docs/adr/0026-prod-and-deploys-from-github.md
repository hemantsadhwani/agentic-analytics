# 26. How does one build reach dev, then prod, from GitHub?

**In one line:** Each push to `main` builds the product once, deploys it to dev and keeps it as a release; a person promotes a release to prod by hand.

## The problem
Until now, a person deployed dev by hand from a laptop, and there was no prod.
A build made twice is two different builds: prod could run code that dev never ran.
Stored AWS keys in GitHub could leak, and a deploy that runs alone could delete live data.

## What we chose

```mermaid
flowchart LR
    A[Push to main] --> B[Tests, then one chat zip and one image]
    B --> C[dev: plan, guard, apply, smoke test]
    C --> D[Release: image tag, zip in S3]
    E[A person runs Promote, types promote] --> F[prod: same zip, same image digest]
    D --> F
    F --> G[prod smoke test]
    H[OIDC token, no keys] -.-> B
```

- GitHub logs in to AWS with a short-lived OIDC token; AWS trusts only this repository, branch `main` and the environment `prod`.
- Only a build that passed dev's smoke test becomes a release: its image gets the tag `release-<commit>`, and its zip and sha256 go to S3.
- Prod changes only when a person runs "Promote to prod" and types `promote`; that is the approval. Promoting an older release is the rollback.
- The promotion checks the zip's sha256 and the image's digest, and a plan guard stops any deploy that would delete or replace something.
- The deploy role can touch only `aref-dev-*` and `aref-prod-*` things (every role it makes wears a fixed boundary), and Terraform state lives in S3 with a lock file.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| AWS access keys stored in GitHub | They never expire; a leak gives the account away. OIDC credentials last one hour. |
| Build again for prod | The second build can differ (a new library release). Prod must run what dev tested. |
| One ECR repository per environment, copy the image | A copy needs Docker on the runner, and the digest can change. Pulling by digest needs no copy. |
| Admin rights for the deploy role | The account holds other workloads; the role must not reach them. |
| A DynamoDB table for the state lock | Deprecated; Terraform 1.11 and later lock with a file in the same S3 bucket. |
| Prod deploys right after dev, on every push | A push is not a decision to change prod. A person picks the release. |
| Keep the zip only as a GitHub artifact | Artifacts are deleted after at most 90 days; a release must outlive them, so it is kept in S3. |

## What it cannot do yet
- The deploy role cannot create a new CloudFront distribution, HTTP API or user pool; a person makes those once.
- Prod runs an image kept in dev's image store: destroying dev would break prod's monthly training run.
- The approval is one person's typed word, not a second person's review: anyone who may run workflows on `main` may promote.

## Try it
```
pytest -q tests/infra/test_deploy_pipeline.py      # the guard, the image release, the role policy, the workflows
terraform -chdir=infra/modules/app test      # dev unchanged, prod runs dev's image (mock AWS)
```
The real setup is in `docs/runbooks/prod_and_deploys.md`.

## In short
> Every push to main runs tests, builds the chat zip and the training image once, deploys them to dev and smoke tests them. A build that passes becomes a release: the image is tagged, the zip and its hash are kept in S3. Prod changes only when a person promotes a release by name; the workflow checks the zip's hash and the image's digest, so prod runs exactly what dev tested, and promoting an older release is the rollback. GitHub logs in to AWS with OIDC, so there are no stored keys, and a plan guard stops any deploy that would delete something.

## New words
| Word | Meaning |
|---|---|
| OIDC | A way for one system (GitHub) to prove to another (AWS) who is calling, with a signed token |
| `sub` claim | The line in GitHub's token that says which repository, branch or environment is asking |
| deploy role | The AWS role the workflow takes on; it holds only the rights a deploy needs |
| permissions boundary | A ceiling on a role: whatever its own policy says, it can do no more than this |
| digest | The fingerprint of an image (`sha256:...`); the same digest means the same bytes |
| GitHub environment | A named target (here `prod`): it keeps a history of deployments and allows only branch `main` |
| release | A build dev ran and tested, kept for prod: an image tag `release-<commit>` and the zip in S3 |
| promote | Put a release into prod, by hand |
| state lock | A small file that says "someone is applying"; a second apply waits |
| plan guard | Our script that reads a Terraform plan and stops on any delete or replace |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**Status:** accepted · 2026-12-05; promotion by hand since the same day (the reviewer rule is not
available on our plan). Bootstrap applied and dev moved to S3 on 5 Dec 2026; prod first applied by
hand; no GitHub run yet. The Evidence table in the runbook holds what was measured.

### The pieces
| Piece | File | What it does |
|---|---|---|
| Bootstrap | `infra/bootstrap/` | Applied once by a person, local state. State bucket `aref-tfstate-<account>`, the GitHub OIDC provider (or the existing one: `create_oidc_provider = false`), the boundary `aref-workload-boundary`, the role `aref-deploy` |
| Deploy policy | `infra/bootstrap/deploy_policy.json.tftpl` | The role's rights, rendered by `templatefile` |
| Boundary | `infra/bootstrap/boundary.json.tftpl` | The ceiling for every `aref-dev-*` / `aref-prod-*` role |
| dev | `infra/envs/dev/` | S3 backend, key `aref/dev/terraform.tfstate`, `use_lockfile = true`; boundary on; lets `aref-prod` functions pull its image; keeps `release-*` images |
| prod | `infra/envs/prod/` | The same module, `name = "aref-prod"`, key `aref/prod/terraform.tfstate`, `force_destroy = var.allow_destroy` (false), schedule on, no image build, `pipeline_image_uri` required |
| Plan guard | `infra/plan_guard.py` | Reads `terraform show -json`; exit 1 on any delete or replace |
| Image release | `infra/image_promote.py` | `find`: reuse the image with the same source content. `release`: add the tag `release-<commit>` to the same manifest, print `<repo>@sha256:...`. `resolve`: print the digest of a tag, change nothing |
| Workflows | `.github/workflows/deploy.yml` (push: build, dev, release), `promote.yml` (by hand: a release to prod), `destroy.yml` (by hand); `ci.yml` gained the `infra` job | See below |

### Trust (who may take the role on)
`StringEquals` on two claims of GitHub's token:
- `token.actions.githubusercontent.com:aud` = `sts.amazonaws.com`
- `token.actions.githubusercontent.com:sub` = one of
  - `<github_subject>:ref:refs/heads/main` (the build and dev jobs: no environment)
  - `<github_subject>:environment:prod` (promote and destroy-prod: they name the environment)

A job that names an environment gets the environment form of `sub`, never the branch form
(GitHub docs). Repositories created after 15 July 2026 use the immutable form
`repo:OWNER@OWNER_ID/REPO@REPO_ID`; the deploy workflow's first job prints the exact value.
The environment `prod` must allow deployments from `main` only: its `sub` does not name the branch.

### The deploy role's rights
| What | Scope | How it is limited |
|---|---|---|
| S3 | `aref-dev-*`, `aref-prod-*` buckets and objects | by name |
| State | `aref-tfstate-<account>`: list; get and put `aref/*`; delete only `aref/*.tflock` | by name; its settings are denied |
| DynamoDB, Lambda, ECR, CodeBuild, Scheduler, SNS, alarms, log groups | `aref-dev-*`, `aref-prod-*` | by name |
| IAM roles | `role/aref-dev-*`, `role/aref-prod-*`; create and put policy only if the role wears `aref-workload-boundary`; pass only to Lambda, CodeBuild, Scheduler | by name and condition |
| API Gateway HTTP APIs | `/apis/*`, never `/apis` (create) | tag `project = agentic-ref` (ids are random) |
| CloudFront distributions | get, update, delete, invalidate; never create | tag `project = agentic-ref` |
| Cognito user pools | `cognito-idp:*` on `userpool/*`; never create | tag `project = agentic-ref` |
| CloudFront policies, origin access controls (read), alarm list, log-group list, sign-in domains | read only, `*` | these reads have no resource to name |
| Origin access control | delete only | no name, no tag; CloudFront refuses to delete one in use, so only unused ones. Update is not granted |
| Bedrock | `InvokeModel` on Titan embeddings v2 in Mumbai | the chat zip's document index, once per build |
| **Denied** | `iam:*` outside the two role prefixes; attaching managed policies; removing a boundary; changing tags on CloudFront, Cognito and API Gateway (tags are the guard there); state bucket settings and old versions; every Region but Mumbai (except IAM, STS, CloudFront) | explicit Deny wins over any Allow |

Why the deploy role never creates a distribution, an HTTP API or a user pool: their ids are
random, so they can be scoped only by tag, and a role that may set tags at creation could also
tag someone else's resource and take it over. A person creates them once (dev already exists;
prod's first apply is by hand), and the role may then change only what already carries the tag.

### The boundary (`aref-workload-boundary`)
S3 object and list actions on the product's buckets; `dynamodb:*` on its tables; log writes on
its log groups; `bedrock:InvokeModel*` on foundation models and inference profiles in Mumbai;
`lambda:InvokeFunction` and `InvokeFunctionUrl` on its functions; ECR push and pull on its
repositories, plus `ecr:GetAuthorizationToken` (no resource); `sagemaker:CallMlflowAppApi`.
A test checks that every action the module's role policies use fits under it.

### One build, two environments
- **Chat zip:** built in the `build` job (Linux, Python 3.12, wheels for Linux ARM64), with the
  Titan index, passed to the dev job as the artifact `chat-lambda-<sha>` (kept 7 days) and checked
  by its sha256. After dev's smoke test, the release step copies the same file to
  `s3://aref-dev-artifacts-<account>/releases/<sha7>/chat_lambda.zip`, with `chat_lambda.zip.sha256`
  and `release.json` (release, full commit, image digest, zip sha256, run id). Promote downloads it
  from there and checks the sha256 before Terraform reads it.
- **Pipeline image:** `package_pipeline_source.py` gives `<commit>-<content hash>`. If ECR already
  has an image whose tag ends in the same content hash, it is reused (`build=false`); otherwise
  CodeBuild builds it. After the dev smoke test passes, `image_promote.py release` adds the tag
  `release-<commit>` to the same manifest (same digest) and prints `<repo>@sha256:...`. Promote
  resolves the tag the person typed to its digest, checks it equals `release.json`, and gives that
  digest to prod's pipeline Lambda. Prod has no ECR repository and no CodeBuild project.
- **Agent service image (ADR-0029, 7 Dec 2026):** the same rule. `package_service_source.py
  --index-from` the chat zip gives `<commit>-<content hash>` (the zip's own index, so no second
  Titan call); reused or built by CodeBuild (`aref-dev-service-image`, which starts the image and
  checks `/healthz` before it pushes); after dev's smoke test (which then requires FastAPI to have
  answered, `smoke.py --expect-service`) it gets the same `release-<commit>` tag, and
  `release.json` names it as `service_image_uri`. Promote resolves that tag in `aref-dev-service`,
  checks it equals `release.json`, and gives the digest to prod's service function. A release
  made before the service image names none, and prod's API stays on the zip function.
- **The rest of prod's config** (Terraform files, the site) comes from the release's own commit:
  promote checks the commit is on `main`, then checks it out. So a promotion never ships config
  that dev did not run, even when `main` has moved on.
- **The page (ADR-0031, 9 Dec 2026)** is not rebuilt from that commit. `deploy.yml` builds the
  console once into `web.zip`, puts it and its sha256 in the release, and `release.json` names the
  hash. Promote checks the hash and uploads that same file with `infra/site_upload.py`, in the
  order dev used. A release made before ADR-0031 has no `web.zip`; its own Terraform writes the
  old page.

### The approval
GitHub's "required reviewers" rule for an environment is offered on private repositories only on
Enterprise plans ("If you are on a GitHub Free, GitHub Pro, or GitHub Team plan, required
reviewers are only available for public repositories"; the wait timer likewise). When this was
written the repository was private on Pro, so no job could wait for a second person. The gate is: prod changes only through `promote.yml`, which runs only by hand
(`workflow_dispatch`), only on `main`, and only when the person types `promote` and names an
existing release. The environment `prod` is still used: deployment branches limited to `main`
(available on private repositories with Pro), a history of every prod deployment, and the OIDC
`sub` `...:environment:prod`.

**Update, 6 Dec 2026.** The product moved to the public repository `hemantsadhwani/agentic-analytics`,
and deploys now run only from there. On a public repository GitHub offers required reviewers, so
the environment `prod` now also needs the owner's review: a promotion waits for a second click,
on top of the typed `promote`. The role trusts only this repository's two subjects.

**Update, 30 Dec 2026.** The repository was renamed to `hemantsadhwani/sales-control-tower`. GitHub redirects the old
address. The role's two subjects carry the repository's name, so the bootstrap was applied again (1 changed: the role's trust).
A deploy to dev used the new `main` subject the same day. A promote used the new `environment:prod` subject on 31 Dec 2026
([record](../runbooks/prod_and_deploys.md#record-the-promote-of-31-dec-2026)).

- **Why the release tag:** dev's repository keeps the last 5 images. Lambda periodically fetches
  its image; if it is gone, the function goes to the Failed state (Lambda docs). The first
  lifecycle rule keeps the last 20 `release-*` images; ECR never lets a lower-priority rule expire
  an image a higher rule matched by tag (ECR docs).
- **Pull rights:** same account, so either side may grant it (Lambda docs). We grant both: prod's
  pipeline role may pull from `aref-dev-pipeline`, and that repository's policy names `aref-prod-*`.

### Index in CI: why not `--no-index`
With `--no-index` every cold start of every environment embeds every chunk again (slower first
answer, a Titan call per cold start). With the index, one Titan call per build (about 3,400
tokens, under $0.0001), and the zip dev tested is the zip prod runs. The cost is one right:
`bedrock:InvokeModel` on one model ARN.

### The image: why build only when its source changed
CodeBuild costs about $0.05 and 10 to 15 minutes. The content hash covers `forecasting/`,
`agentic_reporting/`, `specs/` and the buildspec, so a change there is always rebuilt, and a
change elsewhere (the site, the docs) reuses the same image.

### Settings CI needs, and where they come from
| Setting | Where | Why not in git |
|---|---|---|
| `AWS_DEPLOY_ROLE_ARN`, `TF_STATE_BUCKET` | GitHub repository variables | hold the account id |
| `DEV_MLFLOW_TRACKING_ARN` | GitHub repository variable | holds the account id; empty means dev has no App |
| `PROD_ALARM_EMAIL` | GitHub repository variable, optional | a person's e-mail |
| the switches of prod, `PROD_SALES_PIPELINE` and six more | GitHub repository variables; unset means off | a switch must not need a new build ([part H](../runbooks/prod_and_deploys.md)) |
| image tag (dev) | computed per run, passed with `-var` | changes per build |
| release (prod) | typed by the person running promote; zip and digest read from S3 and ECR | changes per release |
The git-ignored `image.auto.tfvars` and `mlflow.auto.tfvars` still work for a person on a laptop.
A missing setting does not fail Terraform; it plans a delete, and the plan guard stops it.

### Limits that follow from these choices
- The plan guard blocks every delete, even an intended one; a person applies those by hand.
- Prod's pipeline image lives in `aref-dev-pipeline` (pinned by digest, kept by the `release-*`
  rule). `force_delete = true` in dev, so destroying dev deletes that image too, and prod's
  pipeline function goes to the Failed state at its next image fetch. Destroy prod first, or do
  not destroy dev while prod runs.
- One deploy role serves dev and prod. IAM cannot tell the two `sub` values apart after login,
  so what keeps a push from changing prod is the workflow design (no prod step in `deploy.yml`),
  not AWS. Anyone who may push to `main` could change that design. A separate prod role, trusted
  only for `:environment:prod`, is the next step if anyone but the owner gets write access.

### Prod differs from dev only here
`force_destroy = false` (buckets refuse destroy while not empty; Cognito deletion protection on),
monthly schedule on, alarms e-mail `PROD_ALARM_EMAIL`, log retention 30 days, no image build,
no MLflow App (run history in `forecast/mlflow.db`). `destroy.yml` first applies
`allow_destroy = true` to the user pool and the two buckets only, after a typed sentence
(`destroy aref-prod`); like promote, the typed sentence is the approval.

### Module changes (all additive; their defaults leave a stack as it was)
`permissions_boundary` (""), `pipeline_build_enabled` (true), `pipeline_image_uri` (""),
`ecr_pull_extra_names` ([]), `ecr_keep_tag_prefix` (""); outputs `distribution_id`,
`pipeline_image`; seven `moved` blocks (the build parts became lists). Checked offline by
`infra/modules/app/tests/deploy.tftest.hcl` (mock provider): with defaults, the lifecycle rule is
byte for byte the one dev was created with.

What dev's own settings change on the live stack, once (runbook step 12): 7 moves, 7 in-place
updates (the boundary on 6 roles; the repository policy names `aref-prod-*`), and 1 replace: the
ECR lifecycle policy. The AWS provider has no update for it (`policy` forces a new resource), so
adding the `release-*` rule is a delete and a create of the rule object; images are not touched.

### Versions and sources (checked 2026-12-05)
| What | Value | Source |
|---|---|---|
| Terraform | 1.17.3 (CI and laptop); `use_lockfile` GA since 1.11, DynamoDB locking deprecated | releases.hashicorp.com/terraform/, developer.hashicorp.com/terraform/language/backend/s3 |
| `actions/checkout` | v7 | github.com/actions/checkout/releases |
| `actions/setup-python` | v7 | github.com/actions/setup-python/releases |
| `actions/upload-artifact` / `download-artifact` | v7 / v8 | github.com/actions/upload-artifact/releases, .../download-artifact |
| `aws-actions/configure-aws-credentials` | v6 (v6.3.2, 30 Nov 2026) | github.com/aws-actions/configure-aws-credentials/releases |
| `hashicorp/setup-terraform` | v4 | github.com/hashicorp/setup-terraform/releases |
| OIDC `sub` formats, immutable form | as above | docs.github.com/en/actions/reference/security/oidc |
| Required reviewers, wait timer: public repositories only on Free, Pro, Team; deployment branches and environment variables available on private repositories with Pro | as above | docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments |
| Lambda image pull, Failed state | as above | docs.aws.amazon.com/lambda/latest/dg/images-create.html |
| ECR lifecycle evaluation | as above | docs.aws.amazon.com/AmazonECR/latest/userguide/LifecyclePolicies.html |
| API Gateway v2 tag keys | `aws:ResourceTag` listed for Api, Route, Integration, Authorizer | docs.aws.amazon.com/service-authorization/latest/reference/list_amazonapigatewaymanagementv2.html |
| CloudFront tag keys | `aws:ResourceTag` on distribution; none on origin access control | docs.aws.amazon.com/service-authorization/latest/reference/list_amazoncloudfront.html |

### Not proven until the first run
- That API Gateway checks a route's or an authorizer's `aws:ResourceTag` against its API's tags.
  AWS documents this inheritance for REST APIs; for HTTP APIs the keys are listed but the
  inheritance is not written down. If it fails, it fails closed (AccessDenied); the fix is one
  statement naming the two API ids.
- That Cognito checks `aws:ResourceTag` for app-client and group calls on the pool.
- The boundary on the live dev roles: the dev smoke test and one pipeline run right after
  (runbook steps 13 and 14) prove it.

</details>
