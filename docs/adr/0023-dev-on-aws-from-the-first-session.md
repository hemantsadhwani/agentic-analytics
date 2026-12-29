# 23. Why is there a dev copy on AWS from the start?

> The first chat function, `aref-<env>-chat` (a zip), is named below. The code was removed on 29 Dec 2026; the last commit that held it is fbe6688.

**In one line:** Every change ends running in a small, cheap copy on AWS, built from code in this repo, that we can delete at any time.

## The problem
Code that only runs on a laptop can still fail in the cloud.
Files, rights, sizes and time limits are all different there.
If we wait until the end to try the cloud, every problem arrives at once.

## What we chose

```mermaid
flowchart LR
    A[Browser] --> B[CloudFront and the page in S3]
    B --> D[API and chat Lambda]
    D --> E[Bedrock model in Mumbai]
    D --> F[Forecast store file in S3]
    G[Monthly pipeline Lambda] --> F
    H[CodeBuild puts the image in ECR] --> G
    G --> I[MLflow App: runs and model versions]
```

- One Terraform module, called once as `aref-dev`, holds every part; with no servers, an idle day costs about $0.
- The chat reads the forecast store, a file in S3, when it starts. It checks for a new one every 5 minutes.
- The forecast pipeline runs as a Lambda built from a container image. CodeBuild builds the image in AWS, so no laptop needs Docker.
- The forecast tools are reached through MCP, inside the chat Lambda. As an option, they can run as their own Lambda.
- MLflow runs on AWS as a SageMaker MLflow App: the pipeline logs runs and models there, not to a file. It is a switch, on in dev.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| A database or cluster that is always on | It costs money every hour, even when nobody asks anything. |
| Build the image on a laptop | It needs Docker and an ARM machine, and the result depends on the laptop. |
| Put the forecast store inside the chat zip | Each pipeline run would need a new zip and a new deploy. |
| Run our own MLflow server | A server that is always on costs money every hour; the MLflow App has no extra charge. |

## What it cannot do yet
- (Done since 5 Dec 2026, ADR-0026: the Terraform state is in S3 with a lock file; GitHub deploys
  dev on every push to main, and prod is promoted by hand from a release.)
- Sign-in (ADR-0025) has not been checked in a real browser yet, only from a script.

## Try it
```
python infra/build_chat_lambda.py --no-index      # offline: builds the zip, no AWS call
pytest -q tests/test_cloud_dev.py                 # the cloud parts, tested offline
```
The real deploy is in `docs/runbooks/dev_deploy.md`.

## In short
> Every change ends deployed to a dev copy on AWS that costs about nothing when idle. The chat is a Lambda that reads a forecast file from S3. The forecast pipeline is a container Lambda that CodeBuild builds, so no laptop needs Docker. I tested the hard parts offline, like the upload order and MCP over a Lambda, before anything was applied.

## New words
| Word | Meaning |
|---|---|
| Terraform | A tool that creates cloud parts from text files, and deletes them again |
| Lambda | A function that AWS runs only when it is called; you pay per call |
| container image | A packed copy of a program with everything it needs to run |
| CodeBuild | An AWS service that runs build commands for you, on its own machines |
| ECR | AWS's store for container images |
| S3 | AWS's file store |
| CloudFront | AWS's network that serves a site over HTTPS, close to the reader |
| cold start | The first call to a Lambda, when it loads its code and files |
| ETag | A short code S3 gives each version of a file; it changes when the file changes |
| IAM | AWS's rules for who may do what |
| MLflow | A tool that records each training run and keeps a numbered list of model versions |
| MLflow App | MLflow that AWS runs for you (SageMaker AI), reached by its ARN |
| ARN | The full name AWS gives a resource, such as `arn:aws:sagemaker:...:mlflow-app/app-...` |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**Status:** accepted · 2026-12-05. Applied to dev in Mumbai on 2026-12-05 (parts A, B, D and E
of the runbook). What was measured is in the Evidence table at the end.

### The shape (Mumbai, `ap-south-1`)
| Part | What it is | Name |
|---|---|---|
| Page | private S3 bucket, read only by CloudFront (origin access control) | `aref-dev-site-<account>` |
| One address | CloudFront: `/*` to the page, `/api/*` to the API, with a secret header | |
| API | API Gateway HTTP API, 2 requests/s, burst 5 | `aref-dev-api` |
| Chat | Lambda, zip, arm64, Python 3.12, 1024 MB, 29 s, handler `agentic_reporting.cloud_api.lambda_handler` | `aref-dev-chat` |
| Model | `google.gemma-3-12b-it` through the Converse API (`bedrock-converse`); Titan Text Embeddings V2 | |
| Budget | DynamoDB, on demand: 300 questions or $1 per UTC day | `aref-dev-budget` |
| Artifacts | private, versioned, encrypted, HTTPS only; prefixes `data/`, `forecast/`, `build/`; old versions deleted after 30 days | `aref-dev-artifacts-<account>` |
| Image store | ECR, scan on push, keeps the last 5 images plus every `release-*` image (ADR-0026) | `aref-dev-pipeline` |
| Image build | CodeBuild, ARM machine (`amazonlinux-aarch64-standard:3.0`, SMALL), privileged for docker, `infra/buildspec.yml` | `aref-dev-pipeline-image` |
| Pipeline | Lambda from the image, arm64, 2048 MB, 900 s, /tmp 2048 MB, no retries | `aref-dev-pipeline` |
| Schedule | EventBridge Scheduler, `cron(0 2 1 * ? *)` UTC, DISABLED unless `pipeline_schedule_enabled` | `aref-dev-pipeline-monthly` |
| Alarms | chat Errors ≥ 1 in 5 min; pipeline Errors ≥ 1 in 5 min; SNS topic, e-mail only if `alarm_email` is set | `aref-dev-alarms` |
| Optional | the forecast MCP server as a Lambda, function URL, IAM auth (`mcp_lambda_enabled`) | `aref-dev-mcp` |
| Optional | MLflow on AWS: a SageMaker MLflow App made by the CLI; its role by Terraform (`mlflow_app_enabled`, `mlflow_tracking_arn`) | `aref-dev-mlflow`, role `aref-dev-mlflow-app` |

- Every name is built from `var.name`. The module refuses names starting with `agentic-demo`
  (another stack in the same account). Tags: `project=agentic-ref`, `env=dev`, `managed_by=terraform`.
- Module variables (also used by `infra/envs/prod`, ADR-0026): `name`, `chat_model`, `embed_model`,
  `daily_call_cap`, `daily_usd_cap`, `api_rate_limit`, `log_retention_days`,
  `pipeline_schedule_enabled`, `pipeline_image_tag`, `pipeline_memory_mb`, `alarm_email`,
  `mcp_lambda_enabled`, `mlflow_app_enabled`, `mlflow_tracking_arn`, `force_destroy` (true in dev,
  false by default); since ADR-0026 also `permissions_boundary`, `pipeline_build_enabled`,
  `pipeline_image_uri`, `ecr_pull_extra_names`, `ecr_keep_tag_prefix`.

### The chicken and the egg
The pipeline Lambda needs an image that exists only after CodeBuild runs. So
`pipeline_image_tag = ""` (the default) creates no pipeline Lambda, no schedule and no pipeline
alarm. The order is: apply → upload the source zip → run CodeBuild → apply again with the tag.
A tag is fixed to an image digest when the Lambda is updated, so each build pushes its own
tag: `<commit>-<first 10 of the source content hash>` (`infra/package_pipeline_source.py`).

### The forecast store in S3 (`forecasting/remote_store.py`)
- At cold start: GET the store to `/tmp/forecast/forecast_store.sqlite`.
- Then at most every `FORECAST_CHECK_SECONDS` (300): a HEAD for the ETag; a new ETag means a
  new GET to `<file>.part`, then a rename. The ETag kept is the GET's, not the HEAD's.
- No object (404): forecast questions answer "unavailable", as on a laptop with no store.
- S3 errors: keep the copy we have and log `check_failed` or `download_failed`.
- The chat role has `s3:ListBucket` on the bucket, because without it S3 answers a missing
  object with 403, not 404.

### The pipeline Lambda (`forecasting/lambda_handler.py`)
- Downloads `data/adventureworks.sqlite`; restores `forecast/mlflow.db` if there is one (so
  registry versions count up: checked offline, version 1 then 2).
- Runs `pipeline.run(..., track=True)` in `/tmp/pipeline`.
- Uploads in this order: `model_card.md`, `manifest.json`, `backtest_metrics.csv`,
  `mlflow.db`, then **`forecast_store.sqlite` last**, each with metadata `run-id`.
- No temporary key and copy: one S3 PUT is atomic (a reader sees all of the old object or
  all of the new one), and reads are strongly consistent after a write. S3 cannot change
  several objects at once, so the order does that job: readers look only at the store, and
  when they see a new store, the rest of its run is already there.
- The commit label: `pipeline.git_commit()` uses git if it can, else `$GIT_COMMIT` (a build
  argument read from the source zip's `source_manifest.json`), else `unknown`.

### Measured offline (author's Windows laptop, 2026-12-05)
| What | Result |
|---|---|
| One full pipeline run, all models, MLflow on | 29.6 s wall; peak working set 328 MB |
| The same run through the Lambda handler, stub S3 | 31.1 s; upload order as above |
| Chat zip (`--no-index`) | 16.6 MB zipped (limit 50), 60.1 MB unzipped (limit 250): direct upload |
| Chat dependencies | 30 packages, every one with a Linux arm64 CPython 3.12 wheel |
| Pipeline dependencies | 109 packages, every one with a Linux arm64 CPython 3.12 wheel (`forecasting/requirements-lambda.txt`) |

- Lambda settings from these: 2048 MB is a full vCPU (1,769 MB = 1 vCPU) and 6× the measured
  peak; the run is single-threaded (`n_jobs=1`, `num_threads=1`). 900 s is the maximum and
  about 30× the laptop time, for a slower cloud CPU and a cold image.
- Why `infra/linux_deps.py`: `pip --platform` on Windows still judges markers by Windows, so
  `mcp`'s `pywin32; sys_platform=="win32"` breaks a plain install. The script walks the tree
  with Linux, CPython 3.12 markers, pins each package to the tested version, and installs with
  `--no-deps`. pip does not widen a manylinux tag, so it passes glibc 2.17 to 2.34 (Amazon
  Linux 2023). `numba` and `llvmlite` are not needed (statsforecast 2.1 does not use them).
- Modules the laptop run imported that are not pinned (langchain-core, orjson, zstandard,
  OpenTelemetry exporters, pygments) are optional imports of installed packages (for example
  `fsspec` and `httpx` import `zstandard` inside try/except). The first cloud runs (2026-12-05)
  finished with status 200, so none of them was missing.

### The MCP server in the cloud: what we found
- **Default:** the chat calls the forecast tools in-process (`forecasting.client`, transport
  `inprocess`): the same MCP server code, no network hop.
- **Option, built and tested offline, not applied:** the MCP server as its own Lambda.
  The installed SDK (`mcp` 2.3, `mcp/server/streamable_http_manager.py`) has a stateless mode:
  `_handle_stateless_request` makes a fresh transport for each request and keeps no session,
  and with `json_response=True` each POST gets one JSON reply. `run()` holds a task group, and
  may be called once per manager, so `forecasting/mcp_lambda.py` makes a manager per call and
  runs `async with manager.run(): await manager.handle_request(...)`. No web server or adapter
  layer is needed.
- Auth: function URL with `AWS_IAM`. The chat signs each request with SigV4
  (`forecasting/client.py`, `SigV4`, `FORECAST_MCP_AUTH=iam`); its role may call
  `lambda:InvokeFunctionUrl` (only for the IAM-auth URL) and `lambda:InvokeFunction` on that
  one function.
- Offline proof (`tests/test_cloud_dev.py`): the real `mcp.Client` → a mock HTTP transport →
  the Lambda's `handle`. `list_tools` and `call_tool` give the same answer as in-process, and
  every request carries an `AWS4-HMAC-SHA256 ... /ap-south-1/lambda/aws4_request` signature.
- Cost of the option: one forecast question opens 3 MCP sessions (list tools, store meta,
  the call), each about 2 to 3 signed HTTP calls to the MCP Lambda.
- Switch it on: `terraform apply -var mcp_lambda_enabled=true`. That adds the function, its URL,
  its role, and sets `FORECAST_MCP_URL` and `FORECAST_MCP_AUTH=iam` on the chat Lambda.

### MLflow on AWS: a SageMaker MLflow App (option; applied in dev on 2026-12-05)
- **What changes.** With `MLFLOW_TRACKING_URI` set to the App's ARN, `forecasting/registry.py`
  points tracking and the registry at the App and makes the experiment with no local artifact
  folder (the App's store is `s3://<artifacts>/mlflow/`). `forecasting/lambda_handler.py` then
  neither restores nor uploads `forecast/mlflow.db`. Without the variable, nothing changes.
- **Who makes the App.** The CLI (runbook part D). The Terraform resource
  `aws_sagemaker_mlflow_app` exists only from AWS provider 6.35.0 (March 2026); this stack pins
  `~> 5.70` (5.100 installed), and a major provider upgrade of a live stack is its own change.
  Terraform makes the App's role and prints the exact command (`mlflow_create_app_command`).
- **The client.** The `sagemaker-mlflow` plugin (0.7.0, pure Python, needs `boto3>=1.34` and
  `mlflow-skinny>=2.8`) registers the `arn` scheme: it turns
  `arn:aws:sagemaker:ap-south-1:<acct>:mlflow-app/<id>` into `https://mlflow.sagemaker.ap-south-1.app.aws`
  and signs each request with SigV4. Checked offline with MLflow 3.18 (`tests/test_cloud_dev.py`).
  In its default mode, artifacts go straight to S3 with the caller's own credentials.
- **Versions.** The App runs MLflow 3.16 (AWS's version table); the pipeline pins MLflow 3.18.
  The plugin accepts both. A client newer than its server is the first thing to suspect if a
  call fails; the fix is to pin `mlflow==3.16.*` in the `forecast` extra and regenerate.
- **Rights.** The one data-plane action of an MLflow App is `sagemaker:CallMlflowAppApi`, and it
  takes the `mlflow-app` resource, so the pipeline may call this App only. AWS's example App
  role grants `s3:Get*`, `s3:Put*`, `s3:List*` on `*` (the CLI help says AmazonS3FullAccess);
  ours is one prefix of one bucket. The App is made with `AutoModelRegistrationDisabled`, so it
  needs no SageMaker Model Registry rights.
- **Cost.** No additional charge for the App (AWS News Blog, December 2025); S3 for its files.
- **Where.** Mumbai (`ap-south-1`) is in the AWS News Blog's list of Regions.

| Source (checked 2026-12-05) | What it says |
|---|---|
| docs.aws.amazon.com/sagemaker/latest/dg/mlflow.html | MLflow App versions: MLflow 3.16 (latest), Python 3.10 or later |
| docs.aws.amazon.com/sagemaker/latest/dg/mlflow-app-setup-prerequisites-iam.html | App role trust `sagemaker.amazonaws.com`; data-plane action `sagemaker:CallMlflowAppApi` |
| docs.aws.amazon.com/service-authorization/latest/reference/list_amazonsagemaker.html | `CallMlflowAppApi`: resource `mlflow-app*`, ARN `arn:${Partition}:sagemaker:${Region}:${Account}:mlflow-app/${MLflowAppId}` |
| docs.aws.amazon.com/sagemaker/latest/dg/mlflow-track-experiments.html | `mlflow.set_tracking_uri(arn)`; `pip install sagemaker-mlflow` |
| aws.amazon.com/blogs/aws/accelerate-ai-development-using-amazon-sagemaker-ai-with-serverless-mlflow/ | no additional cost; Regions include Asia Pacific (Mumbai) |
| pypi.org/project/sagemaker-mlflow/ | 0.7.0 (2026-11-29); entry points for the `arn` tracking and registry stores |
| github.com/hashicorp/terraform-provider-aws CHANGELOG | 6.35.0: New Resource `aws_sagemaker_mlflow_app` |

**What could fail on the first apply, most likely first:**
1. The App's least-privilege role: if the App lists the bucket outside `mlflow/` or reads a
   bucket setting we did not grant, create ends `CreateFailed` or runs fail with
   `PERMISSION_DENIED`. Widen one action at a time from AWS's example, never to `*`.
2. MLflow 3.18 (client) against 3.16 (App): a call the App does not know. Pin 3.16 (above).
3. The pipeline's S3 upload of the recipe model under `mlflow/`: denied if the App's artifact
   path is not under that prefix. `describe-mlflow-app` shows `ArtifactStoreUri`.
4. An ARN copied with a Windows `\r`: the variable's check rejects it before anything changes.

**What happened on the first apply (2026-12-05):** 1 to 3 did not happen. The App reached
`Created`, the MLflow 3.18 client (with `sagemaker-mlflow` 0.7.0) worked with the 3.16.0 App
with no change, and the run wrote 7 objects under `mlflow/`. Number 4 was not checked.

### Least privilege, per role
| Role | May do | On |
|---|---|---|
| chat | bedrock:InvokeModel | the Gemma and Titan model ARNs in ap-south-1 |
| chat | dynamodb:UpdateItem, GetItem | the budget table |
| chat | s3:GetObject; s3:ListBucket | `forecast/forecast_store.sqlite`; the artifacts bucket |
| chat | logs:CreateLogStream, PutLogEvents | its log group |
| codebuild | s3:GetObject, GetObjectVersion; GetBucketAcl, GetBucketLocation | `build/*`; the bucket |
| codebuild | ecr:GetAuthorizationToken | `*` (this action has no resource) |
| codebuild | push and pull actions | the pipeline repository |
| pipeline | s3:GetObject | `data/adventureworks.sqlite`, `forecast/mlflow.db` |
| pipeline | s3:PutObject; s3:ListBucket | `forecast/*`; the bucket |
| scheduler | lambda:InvokeFunction | the pipeline function |
| lambda service | ecr:BatchGetImage, GetDownloadUrlForLayer | the repository, only for `aref-dev-*` and `aref-prod-*` functions (prod runs dev's released image, ADR-0026) |
| mcp (option) | s3:GetObject; s3:ListBucket; logs | the store; the bucket; its log group |
| pipeline (MLflow option) | sagemaker:CallMlflowAppApi; s3:GetObject, PutObject | this one MLflow App; `mlflow/*` |
| MLflow App (option) | s3:GetObject, PutObject; s3:ListBucket (prefix `mlflow/`); s3:GetBucketLocation | `mlflow/*`; the bucket |

### Known limits (all of them)
- Terraform state is in S3 (`aref-tfstate-<account>`, made by `infra/bootstrap`) with a lock
  file, since 5 Dec 2026 (ADR-0026).
- Sign-in is in (ADR-0025, runbook part E). The public `/api/ask` route stays open to anyone
  with the address, held back by the daily budget, the throttle and the kill switch
  (`api_enabled=false` → 503).
- Report runs and the approval gate run in the cloud since part E (ADR-0025): a report Lambda,
  paused runs in DynamoDB, pages in S3.
- GitHub deploys dev on every push to main; prod is promoted by hand from a release (ADR-0026).
  This runbook is still the way to build dev from zero.
- Without the MLflow App, MLflow artifacts (the recipe files) stay in the Lambda's `/tmp` and
  are lost; only `mlflow.db` (parameters, metrics, registry) is kept in S3. With the App, all
  of it is kept, but its registry starts again at version 1 (the SQLite history is not moved).
- The warehouse is packed into the chat zip, read-only. New data means a new zip.
- The forecast route has run on the real model only through the cloud smoke test (one
  question per run); no golden set has been measured on it with a real model (ADR-0018).
- The site has no custom domain; it uses the CloudFront address.

### Evidence (dev, Mumbai, 2026-12-05)
| What | Value |
|---|---|
| Date applied / destroyed | Applied 2026-12-05. Not destroyed: dev is the live demo |
| Smoke test output | All checks passed: three questions (company total, two periods, forecast), about $0.0006 in all. After part E: all checks passed again, model cost $0.000607 |
| Chat cold start (first `REPORT` line) | not checked |
| CodeBuild build time and image size | Image 467 MB; build time not recorded. Part D image `f94d7de-573270ec10`: build `SUCCEEDED` |
| Pipeline Lambda: duration and max memory used (`REPORT` line) | First run 70.4 s. Run with the MLflow App 71.7 s. Max memory not recorded |
| Gate result of the first cloud run | `auto_arima` promoted: WAPE 25.6% against `ses` 31.5%, all four checks passed |
| MLflow App: create time, MLflow version, first run's registry version | `Created` after a few minutes (not timed); MLflow 3.16.0; `model_version` "1" |
| MLflow App: what was read back | Run `forecast-2013-11` FINISHED, 144 metrics, 23 parameters; model `demand-forecast` version 1; alias `champion` → version 1; 7 objects under `mlflow/` |
| Chat zip with the index (part E) | 57 dependencies; 26.9 MB zipped (limit 50), 101.1 MB unzipped (limit 250); index 118 chunks, 3,383 tokens, $0.000081 |
| Sign-in and the web gate (part E) | 19 of 19 checks passed on the live site with real tokens: see ADR-0025 |
| Cost seen in the bill for the day | not checked |

</details>
