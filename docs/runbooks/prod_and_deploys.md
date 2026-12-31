# Runbook: prod, and deploys from GitHub

Part A (steps 1–7) makes what CI needs, once: Terraform 1.17.3, the state bucket, the OIDC
login and the deploy role, and the GitHub settings. Part B (steps 8–15) moves dev's state to S3
and puts the boundary on dev's roles. Part C (steps 16–22) makes prod, by hand, from the build
dev runs today. Part D (steps 23–29) is the first deploy from GitHub: one build to dev, kept
as a release, then a person promotes that release to prod. Part E (steps 30–31) pauses or
deletes prod. Part F (steps 32–39) is the React console (ADR-0031): the page leaves Terraform,
the AG-UI stream gets its own function URL, and rollback across that change. Part G (step 40) is the right that the
release gate needs. Part H (steps 41–47) switches the sales database and the control tower on, in two promotes.
Why it is built this way: `docs/adr/0026-prod-and-deploys-from-github.md`.
"Continue with Google" for dev and prod (one Google client, two GitHub secrets): `dev_deploy.md`,
steps 43 to 48, and `docs/adr/0028-continue-with-google.md`.

```mermaid
flowchart LR
    A[A: bootstrap and GitHub settings] --> B[B: dev state to S3, boundary on]
    B --> C[C: first prod apply, by hand]
    C --> D[D: push: build, dev, release; then Promote to prod]
    D --> E[E: pause or destroy prod]
    D --> F[F: the React console and the stream]
    D --> G[G: the release gate's right]
    G --> H[H: switch the new parts on, in two moves]
```

**Shell:** Git Bash on Windows, from the repo root. Set these once per window:

```bash
export AWS_PROFILE=agentic AWS_REGION=ap-south-1 PYTHONIOENCODING=utf-8
PY=.venv/Scripts/python.exe   # this repo's virtual environment
TF=~/tools/terraform-1.17.3/terraform.exe   # step 1 puts it there
```

Costs are AWS list prices as I understand them, **not checked on the pricing page**, as in
`dev_deploy.md`. "About $0" means under one US cent. Log group names starting with `/aws/` need
`MSYS_NO_PATHCONV=1` in Git Bash.

## Part A: what CI needs, made once

1. **Get Terraform 1.17.3.** The S3 lock file (`use_lockfile`) needs 1.11 or later, and dev and
   prod now say `required_version = ">= 1.11"`, so 1.9.8 stops with an error.
   ```bash
   mkdir -p ~/tools/terraform-1.17.3 && cd ~/tools/terraform-1.17.3
   curl -sSfLO https://releases.hashicorp.com/terraform/1.17.3/terraform_1.17.3_windows_amd64.zip
   curl -sSfLO https://releases.hashicorp.com/terraform/1.17.3/terraform_1.17.3_SHA256SUMS
   grep windows_amd64 terraform_1.17.3_SHA256SUMS; sha256sum terraform_1.17.3_windows_amd64.zip
   unzip -o terraform_1.17.3_windows_amd64.zip && ./terraform.exe version; cd -
   ```
   You should see the same hash twice (`21755094fca3...b1b9`), then `Terraform v1.17.3`.
   Cost: $0.

2. **Check who you are.**
   ```bash
   aws sts get-caller-identity --query Arn --output text
   ```
   You should see `arn:aws:iam::<account>:user/agentic-builder`, never another project's user.
   Cost: $0.

3. **Publish the workflows, then read this repository's OIDC subject.** The workflows sit in
   `.github/workflows/`. Four matter here: `ci.yml`, `deploy.yml`, `promote.yml`, `destroy.yml`. The other two are
   `scan.yml` (looks for known holes in the packages) and `improve.yml` ([its runbook](improvement_team.md)). Push to `main`, then open the repository's
   **Actions** tab. The `deploy` run shows one green job, **Show the OIDC subject**, and the
   others skipped (no role yet). Its log ends with:
   ```
   sub: repo:hemantsadhwani@<owner id>/sales-control-tower@<repo id>:ref:refs/heads/main
   github_subject for infra/bootstrap: repo:hemantsadhwani@<owner id>/sales-control-tower@<repo id>
   ```
   The ids are there because the repository was made after 15 July 2026 (GitHub's immutable
   subject format). Keep the second value:
   ```bash
   SUBJECT='repo:hemantsadhwani@<owner id>/sales-control-tower@<repo id>'   # paste yours
   ```
   The `ci` run also shows the new `infra` job, green. Cost: $0 (GitHub minutes, see the cost table).

4. **Does the account already have GitHub's OIDC provider?** An account can hold only one per address.
   ```bash
   aws iam list-open-id-connect-providers --query 'OpenIDConnectProviderList[].Arn' --output text
   ```
   If you see `...:oidc-provider/token.actions.githubusercontent.com`, use `OIDC=false` below;
   otherwise `OIDC=true`. Cost: $0.

5. **Plan the bootstrap.** The two settings go in a git-ignored file, so every later plan uses them.
   ```bash
   printf 'github_subject       = "%s"\ncreate_oidc_provider = %s\n' "$SUBJECT" "$OIDC" > infra/bootstrap/terraform.tfvars
   $TF -chdir=infra/bootstrap init && $TF -chdir=infra/bootstrap plan -out=bootstrap.tfplan
   ```
   You should see `Plan: 11 to add, 0 to change, 0 to destroy.` (10 when `OIDC=false`): the
   bucket `aref-tfstate-<account>` and its 6 settings (versioning, encryption, public access
   block, ownership, lifecycle, HTTPS-only policy), the OIDC provider, the policy
   `aref-workload-boundary`, the role `aref-deploy` and its policy. Read the role's trust policy
   in the plan: two `sub` values, ending `:ref:refs/heads/main` and `:environment:prod`.
   Nothing named `agentic-demo` may appear. Cost: $0.

6. **Make it, and keep the two values GitHub needs.**
   ```bash
   $TF -chdir=infra/bootstrap apply bootstrap.tfplan
   STATE_BUCKET=$($TF -chdir=infra/bootstrap output -raw state_bucket)
   $TF -chdir=infra/bootstrap output
   ```
   You should see `Apply complete! Resources: 11 added` (or 10), then `deploy_role_arn =
   "arn:aws:iam::<account>:role/aref-deploy"`, `state_bucket = "aref-tfstate-<account>"`,
   `trusted_subjects` with the two values. The bootstrap's own state stays in
   `infra/bootstrap/terraform.tfstate` (git-ignored); keep it, it is the only record of these five
   things. Cost: about $0 (an empty bucket; IAM is free).

7. **GitHub settings, by hand, in the browser** (repository `hemantsadhwani/sales-control-tower`):
   - **Settings → Environments → New environment →** name it `prod` → **Configure environment**.
     Under **Deployment branches and tags** choose **Selected branches and tags → Add deployment
     branch or tag rule →** type `main` → **Add rule** → **Save protection rules**. The prod `sub`
     does not name the branch, so this rule is what keeps other branches out. Then tick
     **Required reviewers** and add yourself: on a public repository GitHub offers this rule, so a
     promotion waits for your review on top of the typed `promote` (step 27). No environment secrets or variables
     (the repository secrets below are enough).
   - **Settings → Secrets and variables → Actions → Variables → New repository variable**, four times:

     | Name | Value |
     |---|---|
     | `AWS_DEPLOY_ROLE_ARN` | the `deploy_role_arn` output |
     | `TF_STATE_BUCKET` | the `state_bucket` output |
     | `DEV_MLFLOW_TRACKING_ARN` | the `mlflow_tracking_arn` line of `infra/envs/dev/mlflow.auto.tfvars` (without quotes) |
     | `PROD_ALARM_EMAIL` | where prod alarm e-mails go (optional; leave it out for none) |

     The other `PROD_...` variables are switches. They come later, in part H.
   - **Settings → Secrets and variables → Actions → Secrets → New repository secret**, twice:
     `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`, from Google's client file (`dev_deploy.md`
     steps 43 and 44). `deploy.yml` and `promote.yml` stop before the plan if either is missing.
   - **Settings → Actions → General:** if actions are limited, allow `actions/*`,
     `aws-actions/configure-aws-credentials` and `hashicorp/setup-terraform`.

   You should see the environment `prod` with one deployment branch rule (`main`) and the 4
   repository variables (3 if no e-mail), and the 2 repository secrets for Google sign-in.
   Cost: $0.

## Part B: dev's state to S3, and the boundary on dev's roles

8. **Keep a copy of the local state.**
   ```bash
   cp infra/envs/dev/terraform.tfstate infra/envs/dev/terraform.tfstate.pre-s3
   ```
   The copy is git-ignored (`*.tfstate.*`). Cost: $0.

9. **Check the zip on disk is the one dev runs.** The plan in step 12 must not change the chat.
   ```bash
   $PY -c "import base64,hashlib;print(base64.b64encode(hashlib.sha256(open('infra/build/chat_lambda.zip','rb').read()).digest()).decode())"
   grep -o '"source_code_hash": "[^"]*"' infra/envs/dev/terraform.tfstate | sort -u
   ```
   You should see the same value both times (on 5 Dec it was `f+gqSpnW...0Q=`). If not, the
   plan in step 12 also updates the chat and report functions; that is safe, but say so in the
   Evidence table. Cost: $0.

10. **Move the state.** `-force-copy` answers "yes" to "copy the existing state to S3?".
    ```bash
    $TF -chdir=infra/envs/dev init -migrate-state -force-copy -backend-config="bucket=$STATE_BUCKET"
    ```
    You should see `Successfully configured the backend "s3"! Terraform will automatically use
    this backend unless the backend configuration changes.` Cost: $0.

11. **Check the state is in S3 and complete.**
    ```bash
    aws s3 ls "s3://$STATE_BUCKET/aref/dev/"
    $TF -chdir=infra/envs/dev state list | grep -vc '\.data\.\|^data\.'
    mv infra/envs/dev/terraform.tfstate infra/envs/dev/terraform.tfstate.migrated
    ```
    You should see `terraform.tfstate` (about 226 KB), then `74`, the managed resources of
    dev. The local file is no longer read; renaming it stops anyone using it by mistake.
    Cost: $0.

12. **Plan dev with its new settings.** The two `.auto.tfvars` files must still be there.
    ```bash
    $TF -chdir=infra/envs/dev plan -out=dev.tfplan
    ```
    You should see 7 lines `... has moved to ...[0]` (the ECR repository, its lifecycle and
    repository policies, the CodeBuild log group, role, role policy and project), then
    `Plan: 1 to add, 7 to change, 1 to destroy.`:
    - 7 in-place updates: `permissions_boundary` added to the roles `aref-dev-chat`,
      `-codebuild`, `-pipeline`, `-scheduler`, `-report`, `-mlflow-app`; and the ECR repository
      policy, whose `aws:sourceArn` list gains `function:aref-prod-*`.
    - 1 replace: `aws_ecr_lifecycle_policy.pipeline[0] must be replaced`. Its new first rule
      keeps `release-*` images; the provider has no update for this resource. It is a rule
      object: no image is deleted.
    - Outputs: `+ distribution_id`, `+ pipeline_image`.

    If anything else is replaced or destroyed, stop: do not apply. Cost: $0.

13. **Apply, then smoke test dev.** The smoke test proves the boundary left the chat its rights.
    ```bash
    $TF -chdir=infra/envs/dev apply dev.tfplan
    URL=$($TF -chdir=infra/envs/dev output -raw site_url); $PY infra/smoke.py "$URL"
    ```
    You should see `Apply complete! Resources: 1 added, 7 changed, 1 destroyed.`, then
    `[ok] company total`, `[ok] two periods`, `[ok] forecast` and `all checks passed`.
    Cost: about $0.001.

14. **Run the pipeline once: it proves the boundary left the pipeline its rights (S3, MLflow).**
    ```bash
    aws lambda invoke --function-name aref-dev-pipeline --cli-read-timeout 960 \
      --cli-binary-format raw-in-base64-out --payload '{}' infra/build/pipeline_out.json && cat infra/build/pipeline_out.json
    ```
    You should see `"StatusCode": 200` with no `FunctionError`, then JSON with `run_id` and
    `uploaded` ending in `forecast/forecast_store.sqlite`. Cost: about $0.003.

15. **Plan again: nothing left.**
    ```bash
    $TF -chdir=infra/envs/dev plan
    ```
    You should see `No changes. Your infrastructure matches the configuration.` Cost: $0.

## Part C: the first prod apply, by hand

The deploy role may change prod but may not create its CloudFront distribution, HTTP API or
user pool (random ids, guarded only by tags; ADR-0026). So a person makes prod once, from the
build dev runs now: the same zip (step 9) and the same image.

16. **Release the image dev runs, and get its digest.**
    ```bash
    TAG=$(sed -n 's/^pipeline_image_tag *= *"\(.*\)"/\1/p' infra/envs/dev/image.auto.tfvars); echo "$TAG"
    $PY infra/image_promote.py release --repository aref-dev-pipeline --tag "$TAG" --release-tag "release-${TAG%%-*}"
    IMAGE_URI=<the image_uri value printed above>
    ```
    You should see the tag (`f94d7de-573270ec10` on 5 Dec), then `digest=sha256:...`,
    `image_uri=<account>.dkr.ecr.ap-south-1.amazonaws.com/aref-dev-pipeline@sha256:...`,
    `release_tag=release-f94d7de` and `note=tagged`. Cost: $0.

17. **Get prod's providers and connect its state.**
    ```bash
    $TF -chdir=infra/envs/prod init -backend-config="bucket=$STATE_BUCKET"
    ```
    You should see `Successfully configured the backend "s3"!` and `Terraform has been
    successfully initialized!`. Cost: $0.

18. **See what will be made.** For alarm e-mails add `-var "alarm_email=<address>"`, with the
    same address as the GitHub variable `PROD_ALARM_EMAIL` (or leave both out): otherwise the
    first deploy from GitHub plans to delete the subscription, and the plan guard stops it.
    ```bash
    $TF -chdir=infra/envs/prod plan -out=prod.tfplan -var "pipeline_image_uri=$IMAGE_URI"
    ```
    You should see `Plan: 65 to add, 0 to change, 0 to destroy.` (66 with an e-mail). That is
    dev's 74, less the 7 image-build parts and the 3 MLflow parts, plus prod's right to pull
    dev's image (`pull-the-shared-image`). Every name starts with `aref-prod`; the pipeline
    function's `image_uri` is your `@sha256:` value; the user pool has
    `deletion_protection = "ACTIVE"`. Cost: $0.

19. **Make it.** CloudFront is the slow part.
    ```bash
    $TF -chdir=infra/envs/prod apply prod.tfplan
    ART=$($TF -chdir=infra/envs/prod output -raw artifacts_bucket); URL=$($TF -chdir=infra/envs/prod output -raw site_url)
    echo "$ART $URL"
    ```
    You should see `Apply complete! Resources: 65 added` and `aref-prod-artifacts-<account>
    https://<id>.cloudfront.net`. Takes 5 to 15 minutes. Cost: $0 to create.

20. **Give prod its warehouse and its first forecast, then smoke test it.**
    ```bash
    aws s3 cp samples/adventureworks.sqlite "s3://$ART/data/adventureworks.sqlite"
    aws lambda invoke --function-name aref-prod-pipeline --cli-read-timeout 960 \
      --cli-binary-format raw-in-base64-out --payload '{}' infra/build/pipeline_out.json && cat infra/build/pipeline_out.json
    $PY infra/smoke.py "$URL"
    ```
    You should see `upload: ...`, then `"StatusCode": 200` and `uploaded` ending in
    `forecast/forecast_store.sqlite` (the first run pulls dev's image: if it fails with an ECR
    access error, see "What could fail", item 3), then `all checks passed`.
    Cost: about $0.0005 a month to store, $0.003 for the run, $0.001 for the smoke test.

21. **Check the alarms and the schedule.**
    ```bash
    aws cloudwatch describe-alarms --alarm-name-prefix aref-prod --query 'MetricAlarms[].[AlarmName,StateValue]' --output text
    aws scheduler get-schedule --name aref-prod-pipeline-monthly --query State --output text
    ```
    You should see `aref-prod-chat-errors` and `aref-prod-pipeline-errors` (`OK` or
    `INSUFFICIENT_DATA`), then `ENABLED`. With an e-mail, click the confirmation AWS sends.
    Cost: about $0.20 a month for the two alarms.

22. **Create prod's people.** Prod has no users. Make each person as in `dev_deploy.md` step 36,
    with `POOL=$($TF -chdir=infra/envs/prod output -raw user_pool_id)`, and put the approvers in
    the `approver` group. You should see `FORCE_CHANGE_PASSWORD` for each. People who sign in
    with Google need no account; make an approver of one as in `dev_deploy.md` step 47. Cost: $0.

## Part D: the first deploy from GitHub, then the first promotion

A push to `main` changes dev only. Prod changes only when a person runs **Promote to prod**.

23. **Start the deploy.** Push a commit to `main` that touches the product, or open
    **Actions → deploy → Run workflow** on `main`. You should see three jobs: **Show the OIDC
    subject**, **Test, then build the chat zip and the pipeline image once**, **Deploy to dev and
    smoke test**. There is no prod job. Cost: see step 24.

24. **The build job** (about 15 to 30 minutes the first time). In its log you should see
    the pytest summary with `passed` and no `failed`, then `index: <n> chunks, <t> tokens,
    $0.0000..`, `chat zip sha256 <hex>`, then `tag=...` and `build=true` or `build=false`. The
    first run is very likely `build=true`: the laptop's copies of some files have Windows line
    ends, so their content hash differs from Linux's, and CodeBuild builds once (`status
    SUCCEEDED`). Later runs say `build=false` unless `forecasting/`, `agentic_reporting/`,
    `specs/` or the buildspec changed. Cost: about $0.05 when CodeBuild runs, under $0.0001 for Titan.

25. **The dev job.** You should see:
    - `chat_lambda.zip: OK` (the zip the build job made);
    - the plan guard's `Plan: 0 to add, N to change, 0 to destroy.`, all updates: the chat and
      report functions (the zip built on Linux), the pipeline function if a new image was built,
      and `config.json`. The page's files are not in the plan (ADR-0031). If the guard says `STOP`,
      nothing was applied: read the listed deletes;
    - `all checks passed` (the smoke test);
    - the release: `digest=sha256:...`, `image_uri=...@sha256:...`, `release_tag=release-<sha7>`,
      three `upload: ... to s3://aref-dev-artifacts-<account>/releases/<sha7>/...` lines
      (`chat_lambda.zip`, `chat_lambda.zip.sha256`, `release.json`), and `release.json` itself.
      The run's summary page says `Release release-<sha7> ready.`
    Cost: about $0.001.

26. **Check the release is there.** Use the `<sha7>` from step 25.
    ```bash
    ART=aref-dev-artifacts-$(aws sts get-caller-identity --query Account --output text)
    aws s3 ls "s3://$ART/releases/<sha7>/"
    aws ecr describe-images --repository-name aref-dev-pipeline --image-ids imageTag=release-<sha7>       --query 'imageDetails[0].[imageDigest,imageTags]' --output text
    ```
    You should see the three files (the zip about 17 MB), then the digest from step 25 with its
    tags, `release-<sha7>` among them. Cost: $0.

27. **Promote it: this is the approval.** **Actions → Promote to prod → Run workflow**. Branch:
    `main`. **Release to promote:** `release-<sha7>`. **Type exactly: promote:** `promote`. Click
    **Run workflow**. You should see two jobs. **Check the typed confirmation and the release
    name** prints `Promotion of release-<sha7> confirmed by <your GitHub name>.` A typo in
    `promote` or a name that is not `release-` plus 7 hex characters stops here, and nothing is
    done. Cost: $0.

28. **The prod job (about 5 to 10 minutes).** You should see, in order:
    - `release.json` (its `commit` starts with `<sha7>`, its `image_uri` is step 25's);
    - `digest=sha256:...` and `image_uri=...` from `resolve`, equal to `release.json`'s;
    - `chat_lambda.zip: OK` (the zip dev ran, checked against the sha256 stored with it);
    - the release gate (ADR-0057): `release-<sha7> against release-...: to measure: ...`, a score for each
      agent, and its cost. When no agent changed it says `no agent` and costs $0. It needs the deploy
      role's right from step 40;
    - the plan guard's `Plan: 0 to add, N to change, 0 to destroy.` On this first promotion: the
      chat and report functions (prod was made from the laptop's zip), the pipeline function if
      the digest differs from `release-f94d7de`'s, site files that changed (new files are adds),
      and one add if `PROD_ALARM_EMAIL` is set but prod was made without it. Nothing destroyed;
    - `Apply complete!`, `InProgress` (the cache clear), then `all checks passed`.
    The run page shows the `prod` environment with a link to prod's site, and **Settings →
    Environments → prod** lists the deployment. Cost: about $0.001.

29. **Prove it was the same build.**
    ```bash
    for e in dev prod; do aws lambda get-function --function-name aref-$e-chat --query Configuration.CodeSha256 --output text; done
    for e in dev prod; do aws lambda get-function --function-name aref-$e-pipeline --query Code.ResolvedImageUri --output text; done
    ```
    You should see the same `CodeSha256` twice, and the same `@sha256:` digest twice. Copy both
    into the Evidence table: this is the "same build to dev, then prod" proof.
    The agent service image (ADR-0029), once a release carries one:
    ```bash
    for e in dev prod; do aws lambda get-function --function-name aref-$e-service --query Code.ResolvedImageUri --output text; done
    ```
    The same `@sha256:` digest twice, and the smoke test's `served by: the agent service image`.
    **Rollback** is the same as step 27 with an older release name; the guard still refuses
    anything that would delete a resource. Cost: $0.

## Part E: pause or delete prod

**Never destroy dev while prod exists** (`dev_deploy.md` step 22). Prod's pipeline runs an image
kept in dev's repository, and dev's destroy deletes it (`force_delete`); prod's pipeline function
would then fail. Destroy prod first (step 31), or leave dev up.

30. **Pause prod at once (the kill switch).**
    ```bash
    IMAGE_URI=$($TF -chdir=infra/envs/prod output -raw pipeline_image)
    $TF -chdir=infra/envs/prod apply -var api_enabled=false -var "pipeline_image_uri=$IMAGE_URI"
    ```
    Export the switches of part H first, as its last block shows, and read the plan before you say yes: without them it
    deletes what they switched on. Add the same `-var "alarm_email=<address>"` if prod has one, or the plan also deletes the
    e-mail subscription. You should see `2 to change` (the chat and report functions' settings);
    every question then gets HTTP 503 and no model is called. Undo it with `api_enabled=true`, or
    by the next promotion.
    Cost: $0.

31. **Delete prod, only when asked.** **Actions → destroy-prod → Run workflow** (branch `main`),
    type `destroy aref-prod`, **Run workflow**. Typing the sentence is the approval; no job waits
    for a reviewer. You should see the confirm job green, the guards lifted on 3 resources
    (`3 changed`), then the guard's list ending
    `Plan: 0 to add, 0 to change, 65 to destroy.` and `Destroy complete! Resources: 65 destroyed.`
    (66 with an alarm e-mail).
    Users, threads, reports and forecasts in prod are gone; dev and the released image are not
    touched. Making prod again is Part C. Cost: $0.
    **When the sales pipeline is on:** the workflow does not lift the guard on its bucket, `aref-prod-sales-<account>`, or on
    the bucket of uploaded documents. AWS refuses to delete a bucket with files in it, so empty them by hand first. Not tried yet.

## Part F: the React console and the AG-UI stream (ADR-0031)

**This part has run:** dev has served the React console since 9 Dec 2026 (commit `24cfecd`), and prod does so too. What each
step showed was not written down, so its rows under Evidence are empty. Each step below says what it should show.

**What changes, in one picture.** The page is no longer Terraform objects: the build job builds
`web/` once and packs `web.zip`; the dev job uploads it after the apply; the release keeps it;
promote uploads the same file to prod. Two paths, `/api/agui` and `/api/me/agui`, go to a second
function (`aref-<env>-agui`, the same image) through a Lambda function URL that streams. Every
other `/api/*` route stays on API Gateway.

```mermaid
flowchart LR
    A[build: npm ci, npm run build, web.zip] --> B[dev: plan, guard, apply]
    B --> C[URL permission, route AG-UI: 2nd guarded plan once]
    C --> D[upload: assets, root files, index.html last]
    D --> E[smoke: page, headers, old addresses, stream]
    E --> F[release: web.zip + sha256 in release.json]
    F --> G[promote: same web.zip to prod]
```

**The cut-over order, and what a failure leaves.**

| Step | If it fails here, dev is left with |
|---|---|
| 1. Build job: `npm ci`, `npm run build` (type check, Vite, the no-inline-script check), pack `web.zip` | Nothing changed on AWS. The old page, as before. |
| 2. Plan, guard, apply | The guard stops before any change if anything would be deleted. If the apply fails half-way (for example AccessDenied, step 32 not done), what it made stays (an idle function, a policy) and the old page is still served: its files were forgotten by Terraform, not deleted. |
| 3. Add the function URL's invoke permission | The old page. `/api/agui` is not routed yet. |
| 4. Second guarded plan: the two AG-UI behaviours (first run only) | The old page; `/api/agui` still answers API Gateway's 404. |
| 5. Upload: `assets/`, then root files, then `index.html` | Before `index.html`: the old `index.html` with its own files (never deleted), so the old page still works. `privacy.html`, `favicon.svg` and `style.css` may already be the new copies. |
| 6. Invalidate `/` and the root files, wait | The new page, served as soon as the edge cache expires. |
| 7. Smoke test, then the release | A failed smoke test makes no release; dev keeps the new page; prod is untouched. |

In the window between steps 2 and 5 the old page runs under the new strict CSP. It loads only its
own CSS and scripts (`tests/infra/test_web_deploy.py::test_the_old_page_files_are_csp_clean`), so it
works, except its report preview: a `srcdoc` frame inherits the page's CSP, which blocks the
report's inline style and script.

32. **Before the first push: give the deploy role the two new CloudFront rights (once, by hand).**
    The role could only read CloudFront policies. It now needs to create the path function and
    the two response headers policies. `infra/bootstrap/deploy_policy.json.tftpl` gained two
    statements: `AppEdgeFunctions` (functions named `aref-dev-*` and `aref-prod-*` only) and
    `ResponseHeadersPolicies`. A response headers policy has a generated id and no tags, so that
    statement names every response headers policy in the account. On 8 Dec 2026 the account had
    no custom one (`aws cloudfront list-response-headers-policies --type custom`: none).
    ```bash
    $PY -m pytest -q tests/infra/test_deploy_pipeline.py
    $TF -chdir=infra/bootstrap plan -out=boot.tfplan
    $TF -chdir=infra/bootstrap apply boot.tfplan
    ```
    You should see `1 to change` (`aws_iam_role_policy.deploy`), then `Apply complete!`. Without
    this step the first dev apply stops with `AccessDenied` on `cloudfront:CreateFunction` or
    `cloudfront:CreateResponseHeadersPolicy` (see the table above for what that leaves). Cost: $0.

33. **Push to `main`.** The build job now starts with **Build the web console once**. You should see
    `npm ci`, the build's `CSP-clean: ...` line, then `files=<n>` and `sha256=<64 hex>`. If the
    build fails here, nothing on AWS has changed. Cost: GitHub minutes only.

34. **The dev job, first run.** You should see, in order:
    - the guard: about `Plan: 8 to add, N to change, 0 to destroy, 5 to forget.`, then
      `Forgotten (left in AWS, no longer managed by Terraform): 5` and five lines
      `forget   module.app.aws_s3_object.site["app.js"]` (and `index.html`, `privacy.html`,
      `style.css`, `web.js`). The adds: the path function, two headers policies, the streaming
      function, its URL, its permission, its log group, its log policy. `STOP` means a delete:
      nothing was applied;
    - **Let only the function URL invoke**: `aref-dev-agui: added FunctionURLInvokeAllowPublicAccess`;
    - **Route the AG-UI paths**: a second guard line, `Plan: 0 to add, 1 to change, 0 to destroy.`
      (the distribution), then `Apply complete!`. Every later run prints
      `AG-UI routes already planned with host '<id>.lambda-url.ap-south-1.on.aws'.` instead;
    - **Upload the web console**: `uploading <n> files from infra/build/web.zip (sha256 ...)`,
      the `assets/` lines first and `put index.html` last, then
      `invalidation <id>: / /favicon.svg /index.html /privacy.html /report-frame.html ...`;
    - the smoke test: the questions as before, then `[ok] page and headers`, `[ok] old addresses`
      and `[ok] AG-UI stream: first event <a> s, first STEP_STARTED <b> s, last event <c> s, ...`.
      The same timing line is in the run's summary page. `<c>` minus `<b>` well above 0.2 s means
      the steps arrived while the answer was still being made, not in one piece;
    - **Browser check of the real dev site** (not blocking): `1 passed` or `2 passed`;
    - the release: two more uploads, `web.zip` and `web.zip.sha256`, and `release.json` with
      `web_sha256`.
    Cost: about $0.002 (two more model calls in the smoke test, one in the browser check).

35. **Look for yourself (optional).**
    ```bash
    URL=$($TF -chdir=infra/envs/dev output -raw site_url)
    curl -sI "$URL/" | grep -i -E 'content-security-policy|cache-control'
    curl -sI "$URL/chat" | head -1                     # 200: the path function served index.html
    curl -sI "$URL/report-frame.html" | grep -i content-security-policy   # sandbox allow-scripts; ...
    curl -sI "$URL/api/health" | grep -i -c content-security-policy        # 0: the API is unchanged
    curl -sN -X POST "$URL/api/agui" -H 'content-type: application/json' \
      -d '{"threadId":"t","runId":"r","state":{},"tools":[],"context":[],"forwardedProps":{},"messages":[{"id":"u","role":"user","content":"What were sales in 2013?"}]}'
    ```
    The last command prints `data: {"type":"RUN_STARTED",...}` at once, then the steps one by one,
    `: working` every 5 seconds while the model writes, then `STATE_SNAPSHOT` and `RUN_FINISHED`.
    Cost: one model call.

36. **Promote it.** As step 27. The prod job also shows `web.zip: OK`, `Web build sha256 <hex>`
    in the summary, the same two AG-UI steps as dev (the second guarded plan on the first
    promotion only), the upload lines, and the smoke test's `--site` lines. Prod never runs `npm`:
    it uploads the file dev served. Cost: about $0.002.

37. **Rollback to a release that has a web build.** Promote it (step 27). Terraform comes from its
    commit, its own `web.zip` is uploaded, and its `index.html` finds its assets because no deploy
    deletes one. Cost: about $0.002.

38. **Rollback to a release from before ADR-0031 (for example the one prod ran before step 36).**
    Promote cannot do it: that release's Terraform does not know the streaming function, the path
    function or the two headers policies, so its plan deletes them, and the guard says `STOP`
    before anything changes. Prod keeps the new page. To put the OLD page back while keeping
    everything else, upload the old files from that release's commit, by hand:
    ```bash
    C=<the old release's commit>          # release.json's "commit"
    rm -rf /tmp/oldsite && mkdir -p /tmp/oldsite && git archive "$C" infra/site | tar -x -C /tmp/oldsite
    B=$($TF -chdir=infra/envs/prod output -raw site_bucket); D=$($TF -chdir=infra/envs/prod output -raw distribution_id)
    $PY infra/site_upload.py upload --dir /tmp/oldsite/infra/site --bucket "$B" --distribution "$D" --wait
    ```
    You should see five `put` lines ending with `put index.html` (never `config.json`). The old
    page works under the new CSP except its report preview (see "The cut-over order" above). To
    go forward again, promote a release with a web build. Cost: $0.

39. **Old assets.** No deploy deletes anything, so `assets/` grows by one build (about 1 MB) per
    deploy that changed the page. Recommended pruning, by hand, at most monthly: delete an
    `assets/` object only when it is older than 30 days AND no `web.zip` of the last 10 releases
    holds it (a page open in a tab, or a rollback, may still ask for it). Not automated yet.

## Part G: the right the release gate needs (ADR-0057)

Applied on 29 Dec 2026. Without it, a promote of a release whose agents changed stops at the gate, before
anything in prod changes.

40. **Give the deploy role the right to ask the two text models (once, by hand).** The policy
    `aref-deploy-release-gate` allows `bedrock:InvokeModel` on Gemma 3 12B and DeepSeek V3.2 in this
    region, and nothing else. The gate also searches dev's document index and turns those questions into numbers with
    Titan. The role may do both already: each deploy fills that index with the same rights.
    ```bash
    $TF -chdir=infra/bootstrap plan -out=bootstrap.tfplan
    $TF -chdir=infra/bootstrap apply bootstrap.tfplan
    ```
    You should see `Plan: 2 to add, 0 to change, 0 to destroy.`: `aws_iam_policy.deploy_release_gate` and
    `aws_iam_role_policy_attachment.deploy_release_gate`. If the plan names more, read it before you apply. Cost: $0. The gate itself stops at $0.10 a promotion.

## Part H: switch the new parts on, in two moves (ADR-0047, 0049, 0050, 0053, 0055)

GitHub repository variables decide what prod switches on (**Settings → Secrets and variables → Actions → Variables**).
The workflow hands them to Terraform. So the release that dev tested stays as it is, and **a switch is a promote of the same
release**. Set the variables first, then press **Run workflow**: a run reads them when it starts.

Both moves were made on 29 Dec 2026. What they showed is in [the record](#record-the-move-of-29-dec-2026) at the end of this part.

**Why two moves.** With `read`, the app opens a file of the sales database when it starts. An empty database has no such file,
and prod would be down. So the first move makes the database, a person fills it, and the second move reads it.

| Variable | First move | Second move | When it is unset | Off again |
|---|---|---|---|---|
| `PROD_SALES_PIPELINE` | `true` | `true` | `false` | deletes; the plan guard stops it |
| `PROD_SALES_WAREHOUSE` | `load` | `read` | `off` | from `read` to `load`: a promote, no deletes. To `off`: deletes, stopped |
| `PROD_LONG_INVESTIGATIONS` | leave unset | `true` | `false` | deletes, stopped. At once: [long_investigations.md](long_investigations.md), section 6 |
| `PROD_CONTROL_TOWER` | leave unset | `true` | `false` | deletes, stopped. At once: [control_tower.md](control_tower.md), section 5 |
| `PROD_TICKETS` | leave unset | `true` | `false` | deletes, stopped |
| `PROD_JIRA_SECRET_NAME` | leave unset | `aref-prod-jira` | empty: the built-in store | unset it and promote: no deletes |
| `PROD_IMPROVEMENT` | leave unset | leave unset | `false` | deletes, stopped. It stays off on prod: it works on what dev recorded |

**What you see after each move**

| After | People see | You check |
|---|---|---|
| The first move | The new pages. The tower's pages say that it is switched off. Every number still comes from the file in the release | The plan said 0 to destroy, and the step for the sales warehouse answered `{"status": "granted"}` |
| The sales pipeline ran (step 43) | Nothing new | The run ended in `Done`, and `data/sales_names.sqlite` is in the artifacts bucket |
| The second move | The replay button, cases and approvals; long investigations at `/long`; numbers from the database | One replay, one approved ticket in Jira, and the example questions of the chat |

**Never unset a variable that was on.** Terraform then plans to delete what it switched on. The plan guard says `STOP`, and
nothing is applied. Set the variable again, or let an owner read and apply the deletes by hand.

**There is no way back to a release from before the first move.** Such a release does not know the new parts, so its plan
deletes them, and the guard stops it. Promote a newer release, or go back from `read` to `load`.

41. **Set the two variables of the first move, then promote** (step 27). Put in the release that dev tested last.
    You should see about `84 to add` and `0 to destroy`, if prod still runs the release of 24 Dec 2026: 61 for the sales
    pipeline and the database, 23 that no switch holds back (14 of the tower's routes, the nightly feedback file, two alarms).
    The counts are from plans on a computer, against a stand-in for AWS. The number to change is not known before the real plan.
42. **Send the 14 sample files.** The loop in [sales_pipeline.md](sales_pipeline.md), section 3, with
    `B=aref-prod-sales-<account>`.
43. **Fill the database: run the sales pipeline once.** This run also tells the database who may read.
    ```bash
    ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
    aws stepfunctions start-execution --state-machine-arn "arn:aws:states:$AWS_REGION:$ACCOUNT:stateMachine:aref-prod-sales"
    aws s3 ls "s3://aref-prod-artifacts-$ACCOUNT/data/sales_names.sqlite"     # after the run ended in Done
    ```
44. **Compare the numbers before anybody reads them:** `eval.warehouse_parity_eval --names` with prod's names file
    ([sales_pipeline.md](sales_pipeline.md), "The warehouse", step 3). No line may say `DIFFERENT`.
45. **Prepare the second move.** Make the empty index of past cases, make the secret `aref-prod-jira`
    ([tickets_and_jira.md](tickets_and_jira.md), section 1) and check it.
    ```bash
    $PY infra/document_index.py cases --env prod
    JIRA_SECRET_ID=aref-prod-jira $PY -m agentic_reporting.agents.action.jira_check
    ```
    You should see `created index cases-...`, then `Jira reachable, project SCT found`.
46. **Set the variables of the second move, then promote the same release.** The gate finds no changed agent and costs $0.
    You should see about `40 to add` and `0 to destroy`: 18 for long investigations, 15 for the tower, 7 for the tickets.
47. **Run the forecast pipeline once,** so that forecasts come from the database too.
    ```bash
    aws lambda invoke --function-name aref-prod-pipeline --cli-read-timeout 960 \
      --cli-binary-format raw-in-base64-out --payload '{}' infra/build/pipeline_out.json && cat infra/build/pipeline_out.json
    ```

**What each part needs**

| If you set | What happens |
|---|---|
| `PROD_SALES_WAREHOUSE` to `load` or `read` without `PROD_SALES_PIPELINE` | The plan fails: "switch sales_pipeline_enabled on first". Nothing is applied |
| `PROD_SALES_WAREHOUSE=read` before step 43 | The promote stops before the gate and the plan: "the sales database was never filled" |
| `PROD_CONTROL_TOWER` while the database is not read | It works: the tower reads the same file as the chat. New sales data starts a look only with the sales pipeline |
| `PROD_CONTROL_TOWER` without `PROD_TICKETS` | It works, and tickets go to the built-in store. Jira is never asked |
| `PROD_TICKETS` without `PROD_CONTROL_TOWER` | The function exists, but nobody may open a ticket with it |
| `PROD_TICKETS` without `PROD_JIRA_SECRET_NAME` | Tickets go to the built-in store |
| `PROD_JIRA_SECRET_NAME` without `PROD_TICKETS` | Nothing |
| `PROD_LONG_INVESTIGATIONS` without the index of step 45 | The plan passes, but a past case can be neither kept nor found. Make the index first |

**A plan by hand does not know these variables.** Before any `terraform plan` or `apply` for prod on your own computer
(step 30, for example), export the same values, or the plan deletes what they switched on:
```bash
export TF_VAR_sales_pipeline_enabled=true TF_VAR_sales_warehouse=read TF_VAR_long_investigations_enabled=true \
  TF_VAR_control_tower_enabled=true TF_VAR_tickets_enabled=true TF_VAR_jira_secret_name=aref-prod-jira
```

### Record: the move of 29 Dec 2026

One release, release-103e845, promoted twice. Dev runs the same release. All of it was seen on 29 Dec 2026.

| Step | What was seen |
|---|---|
| 40. The release gate's right | Applied: 2 added, 0 changed, 0 destroyed |
| 41. First promote (run #17): `PROD_SALES_PIPELINE=true`, `PROD_SALES_WAREHOUSE=load` | The gate ran inside a promote for the first time and passed: 41 recorded replies read back, 1 asked. Plan: `84 to add, 17 to change, 0 to destroy`. The warehouse step answered `{"status": "granted"}`. Smoke test green |
| 42 and 43. The 14 sample files, and one run of the sales pipeline | Ended in `Done` in about 25 seconds: 14 files landed, 29 tables changed |
| 44. The comparison, on prod's database | 704 stored statements: 604 same; 11 same, rows in another order; 2 same but for a half cent; 55 refused today too; 32 refused only by the warehouse; **0 different**. `FactSales`: 121,253 rows (60,398 internet, 60,855 reseller), $109,809,274.20, the same as dev |
| 45. Before the second move | The index of past cases was there. The Jira check said `Jira reachable, project SCT found` |
| 46. Second promote (run #18): the variables of the second move, `PROD_IMPROVEMENT` unset | The gate passed: no agent had changed. Plan: `40 to add, 10 to change, 0 to destroy`. Smoke test green |
| 47. The forecast pipeline, once | 48.4 seconds. Champion `auto_arima`: WAPE (the error as a share of sales) 25.6%, against the baseline's 31.5% |

**The checks on prod after the second promote**

| Check | What was seen |
|---|---|
| The 13 example questions of the Ask page | Each gave the same status, table and code-written text as dev |
| The 3 example investigations | Answered in 9.5, 10.3 and 4.6 seconds. Models: $0.0020, $0.0019 and $0.0014. No task failed |
| One replay of June 2013, started by a signed-in approver | 5 cases within 10 seconds of the press. The first needed a person within about 30 seconds, three within about 70. One, "Components in France", closed as "No action needed" |
| Its case "All products sold 16% under forecast in June 2013" | Forecast 11,505 units, sold 9,662, 16.02% under. Investigation 7.7 seconds. Demand agent 32.2 seconds, verdict "Watch this series". The ticket was approved with an edit (reason "Wording") and opened in Jira in 5.5 seconds, with `[Replay]` in its title and the labels `case-<id>` and `replay`. Models: $0.00158 |
| How that case ran, on its page | It names the investigation skill, the demand agent's note and the ticket prompt, each with its hash, and release-103e845. Quality counted the edit |
| One demand review, asked by a signed-in person | Completed by the agent, verdict "watch" |
| One long investigation: "Why did Bikes sales in Europe fall in June 2012?" | Done in under 90 seconds: 2 rounds, 2 model calls, $0.0014 of its $0.05 limit. Its past case was kept |
| The pages | A chat with the follow-up "and France?", Approvals (the audit trail shows the decision), Agents, Quality (all five agents 100% for this release) and Operations (0 errors) read right |
| Alarms, logs, runs | All 14 `aref-prod-*` alarms OK. No error line in any prod function's log. No failed Step Functions run |

**Not done, or not seen yet**

- The improvement team is off on prod (`PROD_IMPROVEMENT` unset) and has never run anywhere. Its planted-fault proof has not run.
- No report run was started on prod that day. The Reports page was only read.
- The nightly feedback file has not been seen written on prod yet.
- That a role other than the tower's cannot open a ticket was not tested on AWS, only offline.

### Record: the promote of 31 Dec 2026

One release, release-340f3b1, promoted once (run #19). Dev runs the same release. It changes no agent, no prompt and no
data. It was the first promote after the repository was renamed to `sales-control-tower`.

**What the release holds, since release-103e845**

| Change | Where |
|---|---|
| The repository's new name in links and titles: the demand agent's card, the link to ADR-0035 on Investigate, the pull request link of Quality, the service's title, the report footer | `demand_agent/card.py`, `web/src/screens/Investigate.tsx`, `core/quality.py`, `api/service/create.py`, `agents/report/render_html/template.py` |
| The graph load waits through Neptune's "502: Bad Gateway" (95 seconds at most) | `data/graphdb/backends.py`, [ADR-0030](../adr/0030-knowledge-graph-on-neptune-graph-sessions.md) |
| The three spent sealed sets, and documents | `eval/datasets/`, `docs/` |

**The promote**

| Step | What was seen |
|---|---|
| The dev deploy of the commit before this one (31 Dec) | Its first attempt failed in the graph load: Neptune answered 502 three times within seconds. The second attempt passed. That is why the wait was built |
| The dev deploy of release-340f3b1 | Green at the first attempt, 32 of 32 steps, with the live graph tests against Neptune |
| The release gate, inside the promote | Passed, $0.0000 spent: no agent had changed, so all five kept their scores from release-103e845 |
| The sign-in to AWS from the `prod` environment | Worked. It is the first use of the role's `environment:prod` subject under the repository's new name |
| The run | Green, 28 of 28 steps, about 10 minutes from the start to the end of the smoke test |

**The checks, on dev before the promote and on prod after it**

| Check | What was seen |
|---|---|
| The 3 example investigations, through the live stream | No task failed. The same numbers on dev and prod. On prod the models cost $0.0034, $0.0019 and $0.0014 |
| The 13 example questions of the Ask page, clicked in a browser | Each gave the same status and the same code-written text on dev and prod |
| The link to ADR-0035 on Investigate, and the demand agent's public card | Both show the new address on dev and on prod |
| Control room, Quality and Operations | Read right, no error in the browser's console, 0 errors in Operations' last 24 hours |

**Not done, or not seen yet**

- The signed-in pages and a replay through to a ticket were not clicked for this release: it does not touch them.
- The report footer was not read on a real report.
- The wait has not been seen against a real 502, only against a stand-in client in tests.

## What could fail on the first run (most likely first)

1. **The role cannot be taken on:** `Not authorized to perform sts:AssumeRoleWithWebIdentity`.
   The token's `sub` is not one of `trusted_subjects`. Compare the subject job's `sub:` line with
   `$TF -chdir=infra/bootstrap output trusted_subjects`; a typo in `SUBJECT`, the old `repo:OWNER/REPO`
   form, or the prod environment named differently. Fix `terraform.tfvars`, plan and apply the bootstrap.
2. **`AccessDenied` during a plan, on an API Gateway route, integration or authorizer, or a Cognito
   client, group or identity provider (`cognito-idp:CreateIdentityProvider`, Google sign-in).** The tag condition was not applied to a child resource as expected (ADR-0026,
   "Not proven"). It fails closed: nothing changed. The error names the action and the resource;
   add one Allow statement for `arn:aws:apigateway:ap-south-1::/apis/<dev id>/*` and
   `.../apis/<prod id>/*` (or the two user pool ARNs) in `deploy_policy.json.tftpl`, run the tests,
   apply the bootstrap.
3. **Prod's pipeline cannot pull dev's image** (step 20 or 28, `Lambda does not have permission to
   access the ECR image`). Both sides grant it (prod's role and dev's repository policy, step 12);
   check step 12 was applied: `aws ecr get-repository-policy --repository-name aref-dev-pipeline`
   must name `function:aref-prod-*`.
4. **The plan guard stops dev with deletes of the MLflow role and policies:**
   `DEV_MLFLOW_TRACKING_ARN` is missing or wrong in GitHub. Set it (step 7) and re-run.
5. **A boundary gap:** a dev or prod function logs `AccessDenied` for an action the boundary does
   not list. Steps 13 and 14 catch it before CI runs. Add the action to `boundary.json.tftpl`
   (the test `test_boundary_covers_what_the_live_roles_use` then checks it), apply the bootstrap.
6. **Terraform 1.9.8 used by mistake:** `Unsupported Terraform Core version` or `use_lockfile`
   unknown. Use `$TF` from step 1.
7. **A stale lock** after a cancelled run: `Error acquiring the state lock`. Make sure no run is
   active, then `$TF -chdir=infra/envs/<env> force-unlock <lock id>`.
8. **GitHub minutes:** GitHub does not bill standard runners in a public repository, and this one is public. A private
   copy has a monthly allowance: one deploy uses about 25 to 40 runner minutes, one promotion about 5 to 10.
9. **Promote refuses the release:** `No release release-... in S3 (no zip)`. Only releases made by
   `deploy.yml` after this change have a zip in S3; `release-f94d7de` (tagged by hand on 5 Dec)
   has an image but no zip, so it cannot be promoted, by design. Use the release the deploy run's
   summary names. `... is not on main`: the release's commit was rewritten or is on another branch.
10. **The prod job does not start:** `Branch "main" is not allowed to deploy to prod`. The
   environment's deployment branch rule (step 7) is missing `main`, or misspelled.
11. **ADR-0031, `AccessDenied` on `cloudfront:CreateFunction` or `CreateResponseHeadersPolicy`:**
   step 32 was not applied. The old page is still served. Apply the bootstrap, run the deploy again.
12. **ADR-0031, `POST /api/agui` answers `403` with `{"Message":"Forbidden"}`** (Lambda's own
   shape): the function URL lacks the `lambda:InvokeFunction` statement. Run
   `$PY infra/function_url_access.py ensure --function aref-dev-agui`. A `403` with
   `{"error":"forbidden"}` is the service: the secret header did not arrive (check the `agui`
   origin's custom header in the distribution).
13. **ADR-0031, the smoke test says "looks buffered":** all events arrived together. Check the
   function URL's invoke mode (`aws lambda get-function-url-config --function-name aref-dev-agui`:
   `RESPONSE_STREAM`), the function's `AWS_LWA_INVOKE_MODE=response_stream`, and that the two
   behaviours have compression off. The page still works: the same events arrive at the end.
14. **ADR-0031, `/chat` answers `403` (S3's AccessDenied XML):** the path function is not on the
   site behaviour, or not published. `/` and `/privacy.html` still work.

15. **The release gate refuses (ADR-0057).** Nothing was applied, and prod runs what it ran. Read the named
   questions in the step's log.
   - `below its pass mark`: a changed prompt or model answers worse. Fix it, deploy to dev, promote the new release.
   - `AccessDenied` on `bedrock:InvokeModel` for Gemma or DeepSeek: step 40 was not applied.
   - The money limit was reached: run it again. Replies that were paid once are read back from dev's bucket.

## What it costs

| Item | Price assumed (not checked) | Use | Cost |
|---|---|---|---|
| State bucket | S3 about $0.025 per GB-month | two state files, about 0.5 MB, 90 days of old versions | about $0 |
| Prod at rest, 5 Dec 2026 | 2 alarms × $0.10 a month; S3 and DynamoDB tiny. There are [more alarms](observability.md) since | always on | about $0.007 a day then |
| Released images | ECR about $0.10 per GB-month | dev's repository keeps up to 20 `release-*` images of about 0.7 GB, plus the last 5 | about $0.002 per image per day |
| Prod schedule | Lambda 2 GB × about 120 s | once a month | about $0.003 a month |
| One deploy run | CodeBuild $0.05 only if the image source changed; Titan under $0.0001; a smoke test about $0.001 | per push to `main` that touches the product | $0.001 to $0.06 |
| One promotion | a smoke test about $0.001 | by hand | about $0.001 |
| The release gate | the product's own two text models; only the agents that changed | in each promotion | at most $0.10, then it stops. By hand, for all five agents: $0.012 (29 Dec 2026) |
| Releases in S3 | S3 about $0.025 per GB-month | one zip of about 17 MB per release | about $0.0004 per release per month |
| GitHub Actions | standard runners are free in a public repository | 25 to 40 minutes per deploy, 5 to 10 per promotion | $0 |
| Bootstrap, IAM, OIDC | free | once | $0 |

**Per idle day, dev and prod together, on 5 Dec 2026:** about $0.02 (4 alarms, one or two images, S3). Parts added since have
their idle cost in their own runbooks.

## Evidence

| What | Value |
|---|---|
| Date of bootstrap / migration / first prod apply | 5 Dec 2026 / 5 Dec 2026 / 5 Dec 2026 |
| `github_subject` the role trusts (step 3) | `repo:hemantsadhwani@22186436/sales-control-tower@1397187823` (30 Dec 2026, when the repository was renamed; the `main` subject was used the same day and the `environment:prod` subject on 31 Dec 2026, both under the new name; it ended `/agentic-analytics@1397187823` from 6 Dec, and was a private repository's subject on 5 Dec). The subject carries the repository's name: after a rename, change `infra/bootstrap/terraform.tfvars` and apply the bootstrap (`1 to change`, the role's trust) before the next deploy |
| Bootstrap result (steps 5, 6) | `11 added`; the OIDC provider was created (5 Dec 2026) |
| Dev apply after migration (steps 12, 13) | `1 added, 9 changed, 1 destroyed`: the 7 planned changes plus the chat and report functions (their zip was rebuilt by hand first); the one replace was the ECR lifecycle rule (5 Dec 2026) |
| Dev smoke test, pipeline run, signed-in check under the boundary (steps 13, 14) | all passed (5 Dec 2026) |
| Image released by hand (step 16) | `release-f94d7de` (5 Dec 2026) |
| Prod plan count and apply time (steps 18, 19) | `65 to add` (5 Dec 2026); apply time: |
| Prod pipeline first run: `Duration`, gate result (step 20) | |
| Prod smoke test (step 20) | all checks passed, 6 Dec 2026: company total, two-period profit (+75.4%), forecast; model cost $0.000449 |
| First deploy run: build minutes, `build=` value, dev plan count, release name (steps 24–25) | 6 Dec 2026, deploy #1 from this repository: about 6 minutes end to end, tests, dev apply and dev smoke test all passed; release `release-3c60528` |
| First promotion: release, prod plan count, smoke test (steps 27–28) | 6 Dec 2026, Promote to prod #1: `release-3c60528`, approved by the required reviewer on the `prod` environment; plan check (no delete or replace), apply and prod smoke test all passed; about 3 minutes after approval |
| Same build: chat `CodeSha256` dev / prod, pipeline digest dev / prod (step 29) | 6 Dec 2026, after promotion #1: chat `wIWV7fJ7…` in both; pipeline image `ad6ab463…` in both |
| Cost seen in the bill for the day | |
| ADR-0031 bootstrap change (step 32): plan count, date | |
| ADR-0031 first dev deploy (step 34): guard line, forgotten objects, second plan | |
| ADR-0031 stream on dev (step 34): first event / first step / last event | |
| ADR-0031 first promotion (step 36): release, web sha256 dev = prod | |
