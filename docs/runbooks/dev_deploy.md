# Runbook: the dev stack on AWS, from zero and back to zero

Part A (steps 1–10) puts the page, the chat API and the forecast answers on AWS, using a
forecast store made on a laptop. Part B (steps 11–21) adds the forecast pipeline in the cloud:
CodeBuild builds its image, a Lambda runs it, and alarms watch both. Part C (step 22) deletes everything.
Part D (steps 23 to 30, optional, after part B) moves MLflow to AWS: a SageMaker MLflow App.
Part E (steps 31 to 42, after part A) adds sign-in, each person's own chat, and the report gate on the page.
Steps 43 to 48 add "Continue with Google" for dev and prod (ADR-0028).
Why it is built this way: `docs/adr/0023-dev-on-aws-from-the-first-session.md`.

**Since 5 Dec 2026:** dev's Terraform state is kept in S3 (bucket `aref-tfstate-<account>`, with a
lock file), and GitHub deploys dev on every push to `main` (`deploy.yml`; see
`docs/adr/0026-prod-and-deploys-from-github.md` and `docs/runbooks/prod_and_deploys.md`). This
runbook is still the way to build dev from zero by hand. Before a dev from zero, apply
`infra/bootstrap` first (prod runbook, part A): it makes the state bucket and the permissions
boundary `aref-workload-boundary` that dev's roles use.

**Since ADR-0031 (written 8 Dec 2026, not run yet):** Terraform no longer uploads the page; only
`config.json` stays a Terraform object. Steps below that expect site files in the plan, or clear
the whole cache, describe the old page. A dev built by hand now also needs the page uploaded
after the apply: `npm ci --prefix web && npm run build --prefix web`, then
`$PY infra/site_upload.py upload --dir web/dist --bucket "$($TF $DEV output -raw site_bucket)"
--distribution "$($TF $DEV output -raw distribution_id)" --wait`. The streaming function and its
two CloudFront paths: `prod_and_deploys.md`, Part F.

```mermaid
flowchart LR
    A[A: build zip, apply, upload store, smoke test] --> B[B: apply again, upload data and source]
    B --> C[CodeBuild makes the image]
    C --> D[apply with the image tag]
    D --> E[run the pipeline once, smoke test]
    E --> F[C: destroy]
```

**Shell:** Git Bash on Windows, from the repo root (`agentic-reporting/`). Set these once per window:

```bash
export AWS_PROFILE=agentic AWS_REGION=ap-south-1 PYTHONIOENCODING=utf-8
PY=.venv/Scripts/python.exe   # this repo's virtual environment
TF=~/tools/terraform-1.17.3/terraform.exe   # 1.11 or later: the S3 lock file
DEV="-chdir=infra/envs/dev"
```

Costs are AWS list prices as I understand them, **not checked on the pricing page**. Check them
before you rely on them. "About $0" means under one US cent.
In Git Bash, a log group name starting with `/aws/` needs `MSYS_NO_PATHCONV=1` before the command.
Without it, Git Bash turns the name into a Windows path.

## Part A: the page, the chat and real forecasts

1. **Check who you are.** Every later command acts as this user.
   ```bash
   aws sts get-caller-identity
   ```
   You should see the account and `user/agentic-builder`, never another project's user. Cost: $0.

2. **Build the chat zip, with the document index.** This is the only build step that calls AWS:
   it uses Titan embeddings, once.
   ```bash
   $PY infra/build_chat_lambda.py
   ```
   You should see:
   - `dependencies (57, ...)` (30 before the web gate of part E added LangGraph)
   - `index: <n> chunks, <t> tokens, $0.0000..` (5 Dec 2026: 118 chunks, 3,383 tokens, $0.000081)
   - `wrote infra/build/chat_lambda.zip (...)`. With 57 dependencies (5 Dec 2026): 26.9 MB
     zipped (limit 50) and 101.1 MB unzipped (limit 250). With the 30 of part A only, it was
     about 17 MB and 61 MB.

   If it says `no FactSales view`, run `$PY -m samples.load_adventureworks --views-only` and build again.
   Cost: under $0.0001 (about 3,400 Titan tokens).

3. **Get the Terraform providers.**
   ```bash
   $TF $DEV init -backend-config="bucket=aref-tfstate-$(aws sts get-caller-identity --query Account --output text)"
   ```
   You should see `Successfully configured the backend "s3"!` and `Terraform has been
   successfully initialized!`. The bucket comes from `infra/bootstrap`. Cost: $0.

4. **See what will be made, before anything is made.**
   ```bash
   $TF $DEV plan -out=dev.tfplan
   ```
   You should see `Plan: 41 to add, 0 to change, 0 to destroy.` That is 29 for part A and 12
   that part B uses but that cost nothing while idle. If you applied part A from an earlier
   version, you see `12 to add, 0 to change`. Every name must start with `aref-dev`. If any name
   starts with `agentic-demo`, stop. Cost: $0.

5. **Make it.** CloudFront is the slow part, and Terraform waits until it is ready.
   ```bash
   $TF $DEV apply dev.tfplan
   ```
   You should see `Apply complete!` and outputs such as `site_url`, `artifacts_bucket`,
   `codebuild_project` and `pipeline_function = ""`. Takes 5 to 15 minutes. Cost: $0 to create.

6. **Keep the names you need next.**
   ```bash
   ART=$($TF $DEV output -raw artifacts_bucket); URL=$($TF $DEV output -raw site_url)
   CODEBUILD=$($TF $DEV output -raw codebuild_project); echo "$ART $URL $CODEBUILD"
   ```
   You should see `aref-dev-artifacts-<account> https://<id>.cloudfront.net aref-dev-pipeline-image`.
   Cost: $0.

7. **Upload the laptop's forecast store, before the first question.** The chat Lambda reads
   it when it starts. After that it checks for a new one at most every 5 minutes.
   ```bash
   aws s3 cp forecasting/out/forecast_store.sqlite "s3://$ART/forecast/forecast_store.sqlite"
   ```
   You should see `upload: ... to s3://aref-dev-artifacts-.../forecast/forecast_store.sqlite`
   (about 0.3 MB). If you asked a question before this, wait 5 minutes for the next check.
   Cost: about $0.

8. **Run the smoke test: three questions through the real API.**
   ```bash
   $PY infra/smoke.py "$URL"
   ```
   You should see:
   - `health: HTTP 200, enabled True, ...`
   - `[ok] company total`, `[ok] two periods`, `[ok] forecast`, each with its cost
   - `all checks passed`

   The first answer can take 10 to 25 s, because the Lambda is starting (a cold start). If the
   first answer fails with HTTP 503 or 504, run the smoke test again once.
   Cost: about $0.001 (3 to 6 Gemma calls at about $0.0003 each).

9. **Open the page and click the example questions.**
   ```bash
   start "$URL"
   ```
   You should see the ask page. A forecast answer shows one line per row,
   `expected ... units, 80% range ... to ...`, and a `Made by:` line saying which run made it.
   Cost: about $0.0003 per question.

10. **Read the chat logs.** There is one JSON line per question.
    ```bash
    MSYS_NO_PATHCONV=1 aws logs tail /aws/lambda/aref-dev-chat --since 30m --format short
    ```
    You should see `{"event": "forecast_store", "status": "downloaded", ...}` once. Then you
    should see one `{"event": "ask", "status": ..., "route": ..., "cost_usd": ...}` per question.
    The first `REPORT` line shows how long the cold start took. Cost: about $0.

    Kill switch, at any time: `$TF $DEV apply -var api_enabled=false` makes every question
    answer HTTP 503, and no model is called. To undo it, run the same command with `-var api_enabled=true`.

## Part B: the forecast pipeline in the cloud

The ECR repository keeps the last 5 images, plus every image tagged `release-*` (a build that
passed dev's smoke test and may be promoted to prod; ADR-0026). Prod's pipeline runs such an
image from this repository, by its digest.

11. **Upload the warehouse the pipeline reads.**
    ```bash
    aws s3 cp samples/adventureworks.sqlite "s3://$ART/data/adventureworks.sqlite"
    ```
    You should see `upload: ... data/adventureworks.sqlite` (about 19 MB).
    Cost: about $0.0005 per month to store.

12. **Pack the source code that CodeBuild will build.** It prints the image tag:
    the commit plus a hash of the code.
    ```bash
    TAG=$($PY infra/package_pipeline_source.py | sed -n 's/^IMAGE_TAG=//p'); echo "$TAG"
    ```
    You should see a tag such as `29976e0-bde3265861`, and `infra/build/pipeline_source.zip`
    (about 0.3 MB). The same code always gives the same tag. Cost: $0.

13. **Upload the source zip.**
    ```bash
    aws s3 cp infra/build/pipeline_source.zip "s3://$ART/build/pipeline_source.zip"
    ```
    You should see `upload: ... build/pipeline_source.zip`. Cost: about $0.

14. **Start CodeBuild, then wait for it.** It builds the image on an ARM machine in AWS and
    pushes the image twice, as `:$TAG` and as `:latest`.
    ```bash
    BUILD=$(aws codebuild start-build --project-name "$CODEBUILD" \
      --environment-variables-override name=IMAGE_TAG,value="$TAG",type=PLAINTEXT \
      --query build.id --output text)
    until S=$(aws codebuild batch-get-builds --ids "$BUILD" --query 'builds[0].buildStatus' --output text) \
      && [ "$S" != IN_PROGRESS ]; do sleep 20; done; echo "$S"
    ```
    You should see `SUCCEEDED`. Expect 8 to 15 minutes, which I have not measured. It installs
    about 200 MB of wheels and pushes the image. If you see `FAILED`, read the build log:
    `MSYS_NO_PATHCONV=1 aws logs tail /aws/codebuild/aref-dev-pipeline-image --since 1h`.
    Cost: about $0.05 per build (assumed about $0.0034 per minute × 15 minutes on an ARM SMALL machine).

15. **Check the image is there.**
    ```bash
    aws ecr describe-images --repository-name aref-dev-pipeline --query 'imageDetails[].[imageTags,imageSizeInBytes]' --output text
    ```
    You should see your tag and `latest` on one image, with its size in bytes. I guess about
    0.5 to 1 GB, not measured. Cost: about $0.10 per GB per month to store.

16. **Save the tag, so every later apply and destroy uses it, then apply again.** This creates
    the pipeline Lambda, its monthly schedule (DISABLED), and its alarm.
    ```bash
    echo "pipeline_image_tag = \"$TAG\"" > infra/envs/dev/image.auto.tfvars
    $TF $DEV apply
    ```
    You should see `Plan: 6 to add, 0 to change, 0 to destroy.` The six are the pipeline Lambda,
    its retry setting, the scheduler role and its policy, the schedule, and the pipeline alarm.
    Type `yes`. Then `pipeline_function = "aref-dev-pipeline"`.
    Warning: an apply without this tag deletes the pipeline Lambda. The `.auto.tfvars` file
    prevents that, because Terraform reads it by itself. Cost: $0 at rest.

17. **Run the pipeline once, by hand, and read its result.**
    ```bash
    aws lambda invoke --function-name aref-dev-pipeline --cli-read-timeout 960 \
      --cli-binary-format raw-in-base64-out --payload '{}' infra/build/pipeline_out.json && cat infra/build/pipeline_out.json
    ```
    You should see `"StatusCode": 200`, then JSON holding:
    - `run_id`
    - `trained_through: "2013-11"`
    - the `gate`: champion, promoted and reasons
    - `uploaded`, ending with `forecast/forecast_store.sqlite`

    The laptop took 30 s; expect 1 to 3 minutes here (not measured). If you see
    `"FunctionError"`, read the log in step 18.
    Cost: about $0.003 (2 GB × about 120 s = 240 GB-seconds × $0.0000133).

18. **Read the pipeline log.**
    ```bash
    MSYS_NO_PATHCONV=1 aws logs tail /aws/lambda/aref-dev-pipeline --since 1h --format short
    ```
    You should see `{"event": "pipeline", "status": "uploaded", ...}` five times, the store last.
    Then a `REPORT` line with `Duration` and `Max Memory Used` (about 330 MB on the laptop).
    Write both in the Evidence table. Cost: about $0.

19. **See the chat pick up the new store, then run the smoke test again.**
    ```bash
    curl -s "$URL/api/health"; echo; $PY infra/smoke.py "$URL"
    ```
    Within 5 minutes, health should show `"downloads": 2` and a new `etag`. The forecast answer's
    `Made by:` line should now name the new run. Cost: about $0.001.

20. **Check the alarms.** Alarm e-mails are optional: to get them, apply with
    `-var alarm_email=you@example.com` and click the confirmation e-mail from AWS.
    ```bash
    aws cloudwatch describe-alarms --alarm-name-prefix aref-dev --query 'MetricAlarms[].[AlarmName,StateValue]' --output text
    ```
    You should see `aref-dev-chat-errors` and `aref-dev-pipeline-errors`, each in `OK` or
    `INSUFFICIENT_DATA`. Cost: about $0.10 per alarm per month.

21. **Optional: run the forecast MCP server as its own Lambda.** The chat then calls the
    forecast tools over HTTPS, signed with its IAM role.
    ```bash
    $TF $DEV apply -var mcp_lambda_enabled=true
    $PY infra/smoke.py "$URL"
    ```
    You should see `6 to add, 1 to change`. The six are the MCP function, its URL, role, role
    policy and log group, plus the chat's right to call it. The one change is the chat
    function's settings. Health should then show `"forecast_store": {"source": "mcp-lambda"}`,
    and the smoke test should pass as before. To switch back, apply with
    `-var mcp_lambda_enabled=false`. To turn the monthly schedule on, apply with
    `-var pipeline_schedule_enabled=true`. Cost: about $0.0001 per forecast question.

## Part C: back to zero

22. **Destroy everything.** If prod exists, destroy prod first (`docs/runbooks/prod_and_deploys.md`,
    part E): prod's pipeline runs an image kept in dev's ECR repository, and its Lambda fails once
    that image is gone. If you did part D, delete the MLflow App first (step 30). Terraform
    does not know the App, and destroy deletes the role the App uses.
    ```bash
    $TF $DEV destroy && rm -f infra/envs/dev/image.auto.tfvars
    ```
    Type `yes`. You should see `Destroy complete!` with the same count that was created.
    Takes 5 to 15 minutes, because CloudFront is first disabled, then deleted. Nothing needs
    emptying first. In dev, the buckets have `force_destroy`, so Terraform deletes every
    object version. The ECR repository has `force_delete`, so its images go too, `release-*`
    ones included. The state bucket (`infra/bootstrap`) is not touched.
    Why only in dev: a versioned bucket is slow and error-prone to empty by hand, and dev is
    deleted after every check. The module's default is `false`, so a prod copy refuses to
    delete data. Cost: $0.

## Part D: MLflow on AWS

The pipeline then logs runs and registers models in a SageMaker MLflow App, not in the
`forecast/mlflow.db` file. The App is made with the AWS CLI: the Terraform resource
`aws_sagemaker_mlflow_app` needs AWS provider 6.35 or later, and this stack pins 5.x.
Do part D after part B (the pipeline Lambda must exist). It needs `$ART` and `$CODEBUILD` from step 6.

23. **Make the App's role.** The file keeps the setting for every later apply.
    ```bash
    echo 'mlflow_app_enabled = true' > infra/envs/dev/mlflow.auto.tfvars
    $TF $DEV apply
    ```
    You should see `Plan: 2 to add, 0 to change, 0 to destroy.` The two are the role
    `aref-dev-mlflow-app` and its S3 policy (the `mlflow/` prefix only). Type `yes`. Then the
    output `mlflow_create_app_command = "aws sagemaker create-mlflow-app --name aref-dev-mlflow ..."`.
    Cost: $0.

24. **Create the App, then wait for it.**
    ```bash
    MLFLOW_ARN=$(eval "$($TF $DEV output -raw mlflow_create_app_command)" | tr -d '\r'); echo "$MLFLOW_ARN"
    until S=$(aws sagemaker describe-mlflow-app --arn "$MLFLOW_ARN" --query Status --output text) \
      && [ "$S" != Creating ]; do sleep 20; done
    aws sagemaker describe-mlflow-app --arn "$MLFLOW_ARN" --query '[Status,MlflowVersion,ArtifactStoreUri]' --output text
    ```
    You should see `arn:aws:sagemaker:ap-south-1:<account>:mlflow-app/app-...`, then
    `Created  3.16.x  s3://aref-dev-artifacts-<account>/mlflow/`. AWS says it takes 2 to 3
    minutes. On 5 Dec 2026 it was `Created` after a few minutes (not timed), MLflow 3.16.0. If you see `CreateFailed`, the App's role is the first suspect: see
    "What could fail" in ADR-0023. Cost: $0 for the App ("no additional charge", AWS News Blog);
    only the S3 files it stores.

25. **Pack and upload the new source.** The image now holds the `sagemaker-mlflow` plugin.
    ```bash
    TAG=$($PY infra/package_pipeline_source.py | sed -n 's/^IMAGE_TAG=//p'); echo "$TAG"
    aws s3 cp infra/build/pipeline_source.zip "s3://$ART/build/pipeline_source.zip"
    ```
    You should see a new tag (the code changed) and `upload: ... build/pipeline_source.zip`. Cost: about $0.

26. **Build the image.** The same command as step 14.
    ```bash
    BUILD=$(aws codebuild start-build --project-name "$CODEBUILD" \
      --environment-variables-override name=IMAGE_TAG,value="$TAG",type=PLAINTEXT \
      --query build.id --output text)
    until S=$(aws codebuild batch-get-builds --ids "$BUILD" --query 'builds[0].buildStatus' --output text) \
      && [ "$S" != IN_PROGRESS ]; do sleep 20; done; echo "$S"
    ```
    You should see `SUCCEEDED`. Cost: about $0.05.

27. **Point the pipeline at the App, with the new image.**
    ```bash
    echo "pipeline_image_tag = \"$TAG\"" > infra/envs/dev/image.auto.tfvars
    echo "mlflow_tracking_arn = \"$MLFLOW_ARN\"" >> infra/envs/dev/mlflow.auto.tfvars
    $TF $DEV apply
    ```
    You should see `Plan: 1 to add, 1 to change, 0 to destroy.` The add is the pipeline role's
    `mlflow-app` policy (`sagemaker:CallMlflowAppApi` on this App, S3 on `mlflow/*`). The change is
    the pipeline Lambda: its new image and `MLFLOW_TRACKING_URI` in its environment. Type `yes`.
    Then `mlflow_tracking_arn = "arn:aws:sagemaker:..."`. Cost: $0.

28. **Run the pipeline once and read its log.**
    ```bash
    aws lambda invoke --function-name aref-dev-pipeline --cli-read-timeout 960 \
      --cli-binary-format raw-in-base64-out --payload '{}' infra/build/pipeline_out.json && cat infra/build/pipeline_out.json
    MSYS_NO_PATHCONV=1 aws logs tail /aws/lambda/aref-dev-pipeline --since 15m --format short | grep -E 'inputs_ready|uploaded|REPORT'
    ```
    You should see `"StatusCode": 200` and `"model_version": "1"`: the App's registry is new, so
    it counts from 1 (the old SQLite history is not moved). `uploaded` has four keys and no
    `mlflow.db`. The log shows `"mlflow": "remote", "mlflow_restored": false`, then four
    `uploaded` lines, the store last. Cost: about $0.003.
    On 5 Dec 2026: StatusCode 200, 71.7 s, `model_version` "1", champion `auto_arima`, four
    files uploaded and no `mlflow.db`. The MLflow 3.18 client worked with the 3.16.0 App with
    no change.

29. **Open the MLflow screen.** The link works once, for 5 minutes; the session then lasts 12 hours.
    ```bash
    aws sagemaker create-presigned-mlflow-app-url --arn "$MLFLOW_ARN" --expires-in-seconds 300 \
      --session-expiration-duration-in-seconds 43200 --query AuthorizedUrl --output text
    ```
    You should see one long `https://...` link. Paste it into the browser. You should see MLflow:
    experiment `demand-forecast` with one run
    `forecast-2013-11`, and under Models, `demand-forecast` version 1 with the alias `champion`.
    Cost: $0.

30. **Delete the App, then its role.** The role must outlive the App, so delete the App first.
    ```bash
    aws sagemaker delete-mlflow-app --arn "$MLFLOW_ARN"
    until ! S=$(aws sagemaker describe-mlflow-app --arn "$MLFLOW_ARN" --query Status --output text 2>/dev/null) \
      || [ "$S" = Deleted ]; do sleep 20; done
    rm -f infra/envs/dev/mlflow.auto.tfvars && $TF $DEV apply
    ```
    You should see `Plan: 0 to add, 1 to change, 3 to destroy.` The change is the pipeline
    Lambda, which loses `MLFLOW_TRACKING_URI` (it then uses `forecast/mlflow.db` again). The three
    are the App role, its policy and the pipeline's `mlflow-app` policy. The files under
    `mlflow/` stay in the bucket until step 22. Cost: $0.

## Part E: sign-in and the web gate

People sign in, ask in their own threads, and an approver publishes a report from the page.
Why it is built this way: `docs/adr/0025-sign-in-and-the-web-gate.md`. Run part A first.
The public ask box and `/api/ask` stay exactly as they were.

31. **Build the chat zip again: it now holds LangGraph and the DynamoDB checkpointer.**
    ```bash
    $PY infra/linux_deps.py chat --check && $PY infra/build_chat_lambda.py
    ```
    You should see `57 of 57 have a Linux arm64 wheel`, then `dependencies (57, ...)` and
    `wrote infra/build/chat_lambda.zip`. On 5 Dec 2026, with the index: 26.9 MB zipped (limit
    50) and 101.1 MB unzipped (limit 250). Cost: under $0.0001 (Titan, as in step 2).

32. **See what will be made.**
    ```bash
    $TF $DEV plan -out=dev.tfplan
    ```
    You should see `Plan: 24 to add, 4 to change, 0 to destroy`, if everything else is already
    applied (other parts add their own counts). The 24: the user pool, its app client, domain,
    domain suffix, `approver` group and the JWT authorizer (6); the state and checkpoint tables,
    the report Lambda with its role, role policy, log group and retry setting, the chat's
    `web-gate` policy, 8 signed-in routes and `config.json` (17); and `web.js` (1). The 4
    changes: the chat Lambda (new zip, new settings) and `index.html`, `app.js`, `style.css`.
    Nothing is destroyed or replaced; if the plan says `must be replaced`, stop. Cost: $0.
    On 5 Dec 2026 it said `26 to add, 4 to change, 0 to destroy`: the 24 above, plus 2 for the
    MLflow App's role, because part D was applied in the same window.

33. **Make it.**
    ```bash
    $TF $DEV apply dev.tfplan
    POOL=$($TF $DEV output -raw user_pool_id); URL=$($TF $DEV output -raw site_url)
    ART=$($TF $DEV output -raw artifacts_bucket); echo "$POOL $URL"
    ```
    You should see `Apply complete!`, then `ap-south-1_<id> https://<id>.cloudfront.net`.
    `sign_in_domain` is `https://aref-dev-<6 letters>.auth.ap-south-1.amazoncognito.com`.
    Takes 1 to 3 minutes (CloudFront is not changed). Cost: $0 to create.

    **What could fail here.** The first apply may stop with `Provider produced inconsistent final
    plan`. On 5 Dec 2026 it stopped after creating 14 resources, naming five: three site files,
    `web.js` and the report Lambda. The cause was not investigated. What worked: run `plan` and
    `apply` again (the second plan said `12 to add, 4 to change`), and it finished cleanly.
    ```bash
    $TF $DEV plan -out=dev.tfplan && $TF $DEV apply dev.tfplan
    ```

34. **Make CloudFront serve the new page at once.** It keeps old copies of the page for up to
    a day; this clears them.
    ```bash
    DIST=$(aws cloudfront list-distributions --query "DistributionList.Items[?Comment=='aref-dev: site and API'].Id" --output text)
    aws cloudfront create-invalidation --distribution-id "$DIST" --paths "/*" --query Invalidation.Status --output text
    ```
    You should see `InProgress`; it is done within a few minutes. Cost: $0 (the first 1,000
    paths a month are free).

35. **Check the API refuses a request with no token, and the public API still works.**
    ```bash
    curl -s -w " %{http_code}\n" "$URL/api/me/threads"; $PY infra/smoke.py "$URL"
    ```
    You should see `{"message":"Unauthorized"} 401` from API Gateway (our Lambda never ran),
    then the smoke test's `all checks passed`. Cost: about $0.001.

36. **Create two people: Asha (approver) and Ravi (no role).** Pick your own temporary
    passwords: 12 or more characters, with upper and lower case, a number and a symbol. Each
    person must change it at first sign-in, within 3 days. No e-mail is sent (`SUPPRESS`), so
    give them the password yourself.
    ```bash
    aws cognito-idp admin-create-user --user-pool-id "$POOL" --username asha \
      --user-attributes Name=email,Value=asha@example.com Name=email_verified,Value=true \
      --temporary-password 'Choose-A-Temp-1!' --message-action SUPPRESS --query User.UserStatus --output text
    aws cognito-idp admin-add-user-to-group --user-pool-id "$POOL" --username asha --group-name approver
    aws cognito-idp admin-create-user --user-pool-id "$POOL" --username ravi \
      --user-attributes Name=email,Value=ravi@example.com Name=email_verified,Value=true \
      --temporary-password 'Choose-B-Temp-2!' --message-action SUPPRESS --query User.UserStatus --output text
    aws cognito-idp admin-list-groups-for-user --user-pool-id "$POOL" --username asha --query 'Groups[].GroupName' --output text
    ```
    You should see `FORCE_CHANGE_PASSWORD` twice, then `approver`. Use real e-mail addresses
    if the people should be able to reset a forgotten password. Cost: $0 (10,000 active users
    a month are free).
    On 5 Dec 2026 the passwords were set as permanent with `admin-set-user-password` instead,
    so the "change it at first sign-in" step was not exercised. Keep passwords in a git-ignored
    local file, never in the repo.

37. **Sign in as Ravi and ask in your own thread.**
    ```bash
    start "$URL"
    ```
    Click **Sign in**. The Cognito page opens; sign in as `ravi` with the temporary password,
    then set a new one. You come back to the page and see `Signed in as ravi`, with **Your chat**,
    **My memory** and **Reports** instead of the public ask box. Ask
    `What were internet sales in Canada in 2013?`, then `and France?`. You should see the blue
    line `Read as: What were internet sales in France in 2013?`. Then say
    `remember that MB38 means Mountain-200 Black, 38`: **My memory** shows the term.
    Cost: about $0.0003 per question.

38. **Start a report run as Ravi.** In **Reports**, pick `monthly-business-review` and click
    **Start a report run**. The status goes `Queued`, `Drafting`, then `Waiting for an approver`,
    in about a minute; the preview page appears under it. Ravi sees
    `Only an approver can publish or reject this report.` Read the report Lambda's log:
    ```bash
    MSYS_NO_PATHCONV=1 aws logs tail /aws/lambda/aref-dev-report --since 15m --format short
    ```
    You should see one `{"event": "report_run", "status": "paused", "summary": {...}}` line
    with `numbers_checked`, `llm_calls` and `usd`, and a `REPORT` line with the `Duration`.
    Cost: about $0.001 to $0.002 (about 7 Gemma calls) plus about $0.001 of Lambda time.

39. **Prove the server refuses Ravi, not just the page.** In the browser, press F12, open
    **Console**, and paste this (put the run's id, shown in the Reports table, in `T`):
    ```js
    T = "monthly-business-review-...";
    fetch("/api/reports/" + T + "/decision", {method: "POST", headers: {"content-type": "application/json",
      authorization: "Bearer " + JSON.parse(sessionStorage["aref.auth"]).access},
      body: JSON.stringify({decision: "approve", user: "asha", roles: ["approver"]})})
      .then(r => r.json().then(j => console.log(r.status, j.message)));
    ```
    You should see `403 user '<ravi's sub>' does not have the 'approver' role. Nothing was
    published or recorded.` The forged `user` and `roles` fields changed nothing. Cost: $0.

40. **Sign out, sign in as Asha, and publish Ravi's run.** Click **Sign out**, then **Sign in**
    as `asha` (set her new password). Open the run in **Reports**, type a note, and click
    **Approve and publish**. The status becomes `Published`, `Decided by asha`, and the page
    below it is now the published report. Then check the four-eyes rule: start a run as Asha,
    wait for the gate, and click **Approve and publish** on her own run. You should see, in red,
    `four-eyes rule: you started this run, so another approver must approve it`.
    **Reject** works on her own run. Cost: about $0.003 for the second run.

41. **Read the audit and the published files.**
    ```bash
    aws dynamodb query --table-name aref-dev-state --key-condition-expression "pk = :o AND begins_with(sk, :k)" \
      --expression-attribute-values '{":o":{"S":"org"},":k":{"S":"audit#"}}' --query 'Items[].body.S' --output text
    aws cognito-idp admin-get-user --user-pool-id "$POOL" --username asha --query "UserAttributes[?Name=='sub'].Value" --output text
    aws s3 ls "s3://$ART/reports/" --recursive
    ```
    You should see one JSON row per decision: `"decision": "approved"` with `started_by` = Ravi's
    sub and `decided_by` = Asha's sub (the second command prints Asha's sub), and
    `"decision": "rejected"` if you rejected one. In S3: `reports/previews/<thread>.html` per run, and
    `reports/reports/monthly-business-review/<thread>.md` and `.html` for the published one.
    Cost: about $0.

42. **Optional: check isolation on the real stack.** Signed in as Asha, open the console and
    ask for one of Ravi's thread ids (from his **Threads** list; the id is in the request in
    the Network tab):
    ```js
    fetch("/api/me/threads/<ravi's thread id>", {headers: {authorization: "Bearer " +
      JSON.parse(sessionStorage["aref.auth"]).access}}).then(r => console.log(r.status));
    ```
    You should see `404`, the same as for a made-up id. Cost: $0.

    To switch the web gate off again: `$TF $DEV apply -var auth_enabled=false` (the user pool,
    its users, both tables and their data are deleted). The kill switch (`-var api_enabled=false`)
    also stops signed-in questions and report runs. Part C (step 22) deletes all of it.

### "Continue with Google" (steps 43 to 48)

Anyone with a Google account may sign in and try their own chat and reports. They get no role.
Approvers are added by hand (step 47). The test accounts keep working. Why it is built this
way: `docs/adr/0028-continue-with-google.md`. One Google client serves dev and prod.

| Step | What | Where | Cost |
|---|---|---|---|
| 43 | Make the Google OAuth client | Google Cloud console, in the browser | $0 |
| 44 | Put the id and secret where Terraform and CI read them | git-ignored files; GitHub secrets | $0 |
| 45 | Plan and apply dev | this laptop | about $0 |
| 46 | Sign in with Google | the dev page | about $0 |
| 47 | Make a person an approver | AWS CLI | $0 |
| 48 | Prod | Promote to prod (or by hand) | about $0 |

43. **Make the Google OAuth client** (done once, on 5 Dec 2026; these are the clicks). First get
    the two sign-in domains:
    ```bash
    $TF $DEV output -raw sign_in_domain; echo
    $TF -chdir=infra/envs/prod output -raw sign_in_url | sed 's#/login.*##'
    ```
    You should see `https://aref-dev-<6 letters>.auth.ap-south-1.amazoncognito.com` and the same
    with `aref-prod-`. After the next apply, `output -raw google_redirect_uri` prints the redirect
    address directly. Then, at console.cloud.google.com (wording checked 5 Dec 2026):
    1. Top bar, project picker → **New project** → a name such as `agentic-analytics` → **Create**.
    2. **Menu → Google Auth Platform → Get started.** App name `Agentic Analytics`; user support
       e-mail: yours; **Audience: External**; contact e-mail: yours; agree → **Create**.
    3. **Branding.** Application home page: the prod site address. Privacy policy link: the prod
       site address + `privacy.html`. **Authorized domains → Add domain:** `amazoncognito.com`.
       **Save**.
    4. **Data Access → Add or remove scopes:** tick `openid`, `.../auth/userinfo.email` and
       `.../auth/userinfo.profile` → **Update** → **Save**. Only these three: with them Google
       needs no app review and there is no 100-user cap.
    5. **Audience → Publish app → Confirm.** You should see **Publishing status: In production**.
       In "Testing", only listed test users could sign in.
    6. **Clients → Create client.** Application type **Web application**, name
       `agentic-analytics-cognito`. **Authorized JavaScript origins:** the two sign-in domains
       from above (no path). **Authorized redirect URIs:** each domain + `/oauth2/idpresponse`.
       **Create.**
    7. In the dialog, **Download JSON** and save it as `infra/build/google_client.json`
       (git-ignored). Google shows the secret only once for clients made after June 2025.

    You should see the client in **Clients** with 2 origins and 2 redirect URIs. A changed
    address can take from 5 minutes to a few hours to work at Google. Cost: $0.

44. **Put the id and secret where they are read. Never in a committed file.**
    ```bash
    $PY infra/google_tfvars.py
    git check-ignore infra/envs/dev/google.auto.tfvars infra/envs/prod/google.auto.tfvars
    ```
    You should see `wrote .../infra/envs/dev/google.auto.tfvars` and the same for prod (never the
    values), then both paths again: git ignores them. Terraform reads `*.auto.tfvars` by itself.
    For CI, add two **repository secrets** (not variables): **Settings → Secrets and variables →
    Actions → Secrets → New repository secret**, `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`.
    To copy a value without showing it, put it on the clipboard and paste it into GitHub:
    ```bash
    $PY -c "import json; print(json.load(open('infra/build/google_client.json'))['web']['client_id'], end='')" | clip
    $PY -c "import json; print(json.load(open('infra/build/google_client.json'))['web']['client_secret'], end='')" | clip
    ```
    You should see the two secrets listed (GitHub never shows their values again). Without them,
    `deploy.yml` and `promote.yml` stop before the plan with `Missing GitHub secret(s):
    GOOGLE_CLIENT_ID GOOGLE_CLIENT_SECRET`. Cost: $0.

45. **Plan and apply dev.** The chat code changed (`agentic_reporting/core/names.py`), so build the
    zip first, as in step 31.
    ```bash
    $PY infra/build_chat_lambda.py
    $TF $DEV plan -out=dev.tfplan
    ```
    You should see `0 to destroy`. Added: the Google provider and `privacy.html`. Changed: the
    app client (providers `COGNITO` and `Google`, scope `profile`), the chat and report Lambdas
    (new zip; the chat gets `AUTH_USERINFO_URL`), `config.json` (`"google": true`), `index.html`,
    `style.css` and `web.js`. If it says `must be replaced` or `destroy`, stop. Then:
    ```bash
    $TF $DEV apply dev.tfplan && $TF $DEV output -raw google_sign_in_url; echo
    ```
    and clear CloudFront as in step 34. You should see `Apply complete!` and an address with
    `identity_provider=Google`. Opening it shows Google's account chooser, not the Cognito form
    (it is only a check: the page adds PKCE, so sign in from the page). Cost: about $0.

46. **Sign in with Google.** Open the dev site and click **Continue with Google**. You should see
    Google's account chooser at once (no Cognito form), then the page again with
    `Signed in as <your first name>` a moment later, and **Your chat**, **My memory**, **Reports**.
    There is no approve button. In another window, open the site with `?test-account` at the end of
    the address and sign in with a test account (**Sign in with a test account**): it works as before. Check the new user:
    ```bash
    aws cognito-idp list-users --user-pool-id "$POOL" --filter 'username ^= "google_"' \
      --query 'Users[].[Username,UserStatus]' --output text
    ```
    You should see `google_<long number>  EXTERNAL_PROVIDER`. If Google shows
    `redirect_uri_mismatch` or `origin_mismatch`, an address in step 43.6 is wrong or not active
    yet. Cost: about $0 (one sign-in; a few questions about $0.0003 each).

47. **Make a person an approver** (after their first Google sign-in: Cognito makes the user then).
    ```bash
    aws cognito-idp list-users --user-pool-id "$POOL" --filter 'email = "<their e-mail>"' \
      --query 'Users[].[Username,UserStatus]' --output text
    aws cognito-idp admin-add-user-to-group --user-pool-id "$POOL" \
      --username "google_<the number from above>" --group-name approver
    aws cognito-idp admin-list-groups-for-user --user-pool-id "$POOL" \
      --username "google_<the number>" --query 'Groups[].GroupName' --output text
    ```
    You should see one `google_...  EXTERNAL_PROVIDER` line (if a test user has the same e-mail,
    pick the `google_` one), then `approver`. The role is in the token from their **next**
    sign-in: they click **Sign out**, then **Continue with Google**, and see `(approver)` after
    their name. To take it away: `admin-remove-user-from-group` with the same arguments.
    Cost: $0.

48. **Prod.** The next **Promote to prod** passes the GitHub secrets to Terraform, so prod gets
    the same provider (see `prod_and_deploys.md`). By hand instead: the same plan and apply with
    `-chdir=infra/envs/prod` (its `google.auto.tfvars` is there from step 44). Make prod's
    approvers as in step 47 with `POOL=$($TF -chdir=infra/envs/prod output -raw user_pool_id)`.
    You should see `0 to destroy` in the plan. Cost: about $0.

    **To switch Google off:** delete both `google.auto.tfvars` files, then plan and apply by
    hand: the plan deletes only the provider. CI cannot do it on purpose: the secret check, or
    else the plan guard, stops it. The Google users stay in the pool but cannot sign in.

## What it costs

| Item | Price assumed (Mumbai, list, not checked) | Use | Cost |
|---|---|---|---|
| Bedrock Gemma 3 12B | $0.11 in / $0.34 out per 1M tokens | about 2,000 in + 200 out per answer | about $0.0003 per answer |
| Lambda arm64 | $0.0000133 per GB-second, $0.20 per 1M requests | chat: 1 GB × 3 s; pipeline: 2 GB × about 120 s | $0.00004 per answer; $0.003 per pipeline run |
| API Gateway HTTP API | about $1 per 1M requests | 2 per question | about $0.000002 |
| DynamoDB on demand | about $1.25 per 1M writes | 2 writes per question | about $0.0000025 |
| CloudFront | about $0.11 per GB to India, about $0.01 per 10,000 requests | a page is about 30 KB | about $0 |
| CodeBuild ARM SMALL | about $0.0034 per minute | about 15 minutes per build | about $0.05 per build |
| ECR | about $0.10 per GB-month | one image of 0.5 to 1 GB, up to 5 kept plus `release-*` ones | $0.002 to $0.003 per day per image |
| S3 | about $0.025 per GB-month | about 0.04 GB (data, store, MLflow file, source, old versions) | about $0.00003 per day |
| CloudWatch alarms | about $0.10 per alarm-month | 2 alarms | about $0.007 per day |
| CloudWatch Logs | about $0.50 to $0.67 per GB ingested | about 1 KB per question, about 50 KB per pipeline run | about $0 |
| EventBridge Scheduler, SNS | about $1 per 1M runs; e-mails free at this volume | one run a month | about $0 |
| Cognito user pool, Lite (part E) | 10,000 monthly active users free (cognito pricing page, checked 2026-12-05) | 2 to 5 people | $0 |
| Report Lambda (part E) | as Lambda above | 1 GB × about 60 s per report run | about $0.001 per run, plus about 7 Gemma calls (about $0.002) |
| DynamoDB, part E | as above, plus about $0.25 per 1M reads | about 10 writes per signed-in question, about 50 per report run | about $0.0001 per run |
| SageMaker MLflow App (part D) | no additional charge (AWS News Blog, checked 2026-12-05); service limits apply | one App, one run a month | $0, plus S3 for its files (a few KB per run) |

**Per idle day:**
- Part A only: about $0, because nothing runs and S3 holds under 1 MB.
- With part B: about $0.01. That is 2 alarms × $0.10 ÷ 30 = $0.0067, plus one image at about
  0.7 GB × $0.10 ÷ 30 = $0.0023, plus S3 at about $0.00003. So about $0.30 a month.

**Per question:** about $0.0003 to $0.0004, almost all of it Gemma. The day stops at
300 public questions, or at $0.20 of model spend from all routes together, whichever comes first.

**One full run of this runbook:** roughly $0.06. Most of it is one CodeBuild build.

## Evidence (dev, Mumbai, 5 Dec 2026)

Parts A, B, D and E were applied. Part C (destroy) was not run: dev is the live demo.
Steps 37 to 42 were checked from a script with real tokens, not by clicking in a browser.

| What | Value |
|---|---|
| Date applied / destroyed | Applied 5 Dec 2026. Not destroyed |
| `plan` resource counts (steps 4, 16, 21) | not recorded here |
| Apply time (step 5) | not recorded here |
| Zip size, with the index (steps 2, 31) | 57 dependencies; 26.9 MB zipped (limit 50), 101.1 MB unzipped (limit 250); index 118 chunks, 3,383 tokens, $0.000081 |
| Smoke test output (steps 8 and 19) | All checks passed: three questions, about $0.0006 in all |
| Chat cold start (first `REPORT` line, step 10) | not checked |
| CodeBuild time and image size (steps 14, 15) | Image 467 MB; build time not recorded |
| Pipeline `Duration` and `Max Memory Used` (step 18) | First run 70.4 s; max memory not recorded |
| Gate result of the first cloud run (step 17) | `auto_arima` promoted: WAPE 25.6% against `ses` 31.5% |
| **Part D:** MLflow App (steps 23, 24) | App `aref-dev-mlflow` made with the command Terraform prints; `Created` after a few minutes (not timed); MLflow 3.16.0 |
| **Part D:** new image (steps 25, 26) | Tag `f94d7de-573270ec10`, CodeBuild `SUCCEEDED`. The image holds MLflow 3.18 and `sagemaker-mlflow` 0.7.0 |
| **Part D:** apply (step 27) | 1 to add (the pipeline role's `mlflow-app` policy), 1 to change (the pipeline Lambda: new image and `MLFLOW_TRACKING_URI`) |
| **Part D:** pipeline run (step 28) | StatusCode 200, 71.7 s, run id `e99332b65d5640d9bf0e54b0215e7c64`, `model_version` "1". Champion `auto_arima`: WAPE 25.6% against `ses` 31.5%, bias -4.1%, coverage 95.2%, pinball 25.97 against 28.01. Log: `"mlflow": "remote", "mlflow_restored": false`; four files uploaded, no `mlflow.db` |
| **Part D:** read back from the App (MLflow client, not the screen of step 29) | Run `forecast-2013-11` FINISHED, 144 metrics, 23 parameters; registered model `demand-forecast` version 1; alias `champion` → version 1; 7 objects under `mlflow/` in the bucket |
| **Part D:** step 29 (the MLflow screen) and step 30 (delete the App) | Not run. The App is left running; the App itself has no charge |
| **Part E:** plan and apply (steps 32, 33) | Plan 26 to add, 4 to change, 0 to destroy. First apply stopped after 14 resources ("Provider produced inconsistent final plan"); second plan 12 to add, 4 to change; apply clean. Apply time not recorded |
| **Part E:** no token (step 35) | `{"message":"Unauthorized"} 401`; smoke test passed all checks, model cost $0.000607 |
| **Part E:** users (step 36) | asha (group `approver`) and ravi (no role); passwords set as permanent, so the first-sign-in change was not exercised |
| **Part E:** chat and memory (steps 37, 42) | ravi: Canada 2013 answered 1,085,632.6 ($0.00014); "and France?" read as the full question, 1,578,511.8; MB38 saved and listed; one thread, 3 turns. asha asking for ravi's thread: 404; asha's thread list: empty |
| **Part E:** report run (step 38) | Paused at the gate after 57 s: 7 sections, 52 numbers checked, 2 flagged unverified, 10 model calls, $0.0036, preview 46,843 bytes. Lambda `Duration` line not recorded |
| **Part E:** 403 messages (steps 39, 40) | ravi approving: 403 "does not have the 'approver' role. Nothing was published or recorded." asha approving her own run: 403, four-eyes rule. asha rejecting it: rejected |
| **Part E:** publish (step 40) | asha approved ravi's run; report written to `reports/monthly-business-review/<thread>.html` and served; approving again: 409 |
| **Part E:** a tampered token | 401 |
| Audit rows with `started_by` / `decided_by` (step 41) | not checked (not read back with the CLI) |
| Sign-in page in a real browser (steps 37, 40) | not checked |
| API throttling with several users | not checked |
| Cost seen in the bill for the day | not checked |
