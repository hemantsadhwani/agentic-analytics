# Everything on AWS

Terraform (a tool that makes cloud resources from files) builds each environment, and small Python scripts do what it cannot. There are two environments, **dev** and **prod**, from
one module. A push to `main` changes dev. Prod changes only when a person promotes a release
([ADR-0026](../docs/adr/0026-prod-and-deploys-from-github.md)).

## Start reading here
1. [`modules/app/`](modules/app/README.md): every resource of one environment.
2. `envs/dev/main.tf` and `envs/prod/main.tf`: the same module with different switches.
3. `../.github/workflows/deploy.yml`: the order in which it all runs.

## The flow of a deploy
1. `deploy.yml` runs the tests, then builds the chat zip, two images and the page, once.
2. `document_index.py` and `neptune_graph.py` make what this Terraform version cannot.
3. Terraform plans dev. `plan_guard.py` stops the deploy if anything would be deleted.
4. After the apply, `site_upload.py` uploads the page, and `smoke.py` asks the live site real questions.
5. The build is kept as a release. `promote.yml` asks the release gate, then gives prod the same files.

## The folders
| Folder | What is in it |
|---|---|
| `modules/app/` | One environment: functions, tables, the web address, sign-in, state machines, alarms |
| `envs/dev/`, `envs/prod/` | The two environments. Their `variables.tf` hold the switches. On prod, seven of them get their value from GitHub variables in a promote |
| `bootstrap/` | Made once, by a person: the state bucket, the deploy role and its limits |
| `service/` | The Docker image of the agent service |
| `cloudfront/` | The small function that turns page addresses into `index.html`, with its test |
| `service_evidence/`, `finetune_evidence/` | Two stacks that ran once for a measurement and were destroyed ([service](../docs/evidence/service_on_ecs.md), [model serving](../docs/evidence/vllm_bench.md)) |

## The scripts
| File | What it does |
|---|---|
| `build_chat_lambda.py`, `linux_deps.py` | The chat zip, with packages built for Linux |
| `package_service_source.py`, `package_pipeline_source.py`, `buildspec.yml` | The source that AWS builds the two images from |
| `image_promote.py` | One image, used by dev and then by prod |
| `plan_guard.py` | Refuses a plan that deletes or replaces something |
| `document_index.py` | The document index in S3 Vectors: makes it and fills it |
| `neptune_graph.py` | The knowledge graph's session: makes it, shows it, deletes it |
| `function_url_access.py` | The second right that a function's own address needs |
| `google_tfvars.py` | Google sign-in settings from Google's file |
| `site_upload.py` | Uploads the page in a safe order |
| `smoke.py` | Questions to a deployed site, and a look at every page address |
| `load_test.py` | A small load test |
| `trace_show.py` | One trace as a tree, from the logs |
| `ci_checks.py` | Two questions that CI answers in code |

## Rules
- Never change AWS by hand where Terraform owns it. Switch a part off in `envs/<env>/variables.tf`, or on prod with its GitHub variable ([part H](../docs/runbooks/prod_and_deploys.md)).
- A switch that removes resources needs a person: the plan guard stops the deploy.
- Every role of the module wears the limit from `bootstrap/`, so no role can get more rights than that.

How to run it: [prod and deploys](../docs/runbooks/prod_and_deploys.md), [dev from zero](../docs/runbooks/dev_deploy.md),
[the control tower's first deploy](../docs/runbooks/first_deploy_of_the_tower.md).
