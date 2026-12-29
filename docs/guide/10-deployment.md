# 10. Where does it run?

**In one line:** Serverless on AWS in Mumbai: it costs almost nothing when nobody uses it.

## The idea
The product runs on AWS, in Mumbai, with no servers to manage.
Each part runs only when someone asks, so idle cost is close to zero.
Terraform builds it all from code, in `infra/modules/app` and `infra/envs/dev`.
It went live in Mumbai on 5 Dec 2026.
The Kubernetes files in `deploy/k8s` are an older option, not the main path.

## Picture

```mermaid
flowchart LR
    A[Browser] --> B[CloudFront]
    B --> C["S3 (web page)"]
    B --> D["API Gateway (request limits)"]
    D --> E["Lambda (the chatbot)"]
    E --> F["Bedrock (the model)"]
    E --> G["DynamoDB (daily budget)"]
```

## How it works here

| Part | Its job |
|---|---|
| CloudFront | The front door, over HTTPS |
| S3 | Holds the web page, and the forecast file |
| API Gateway | Takes questions, and limits how many |
| Lambda | Runs the chatbot code, only when asked |
| DynamoDB | Counts each day's calls and spend |
| Bedrock | Runs the model (Gemma 3 12B) and embeddings, in Mumbai |

## Try it

```
pytest -q tests/infra/test_cloud_dev.py
python -m agentic_reporting.api.demo_api --serve
```

The second command runs the same API on your machine, with a fake model.
Deploy steps are in [the dev deploy runbook](../runbooks/dev_deploy.md).

## Common mistakes
- Building dev and prod in different ways. A test in dev then proves nothing.
- Leaving a stack running when nobody uses it.

## New words

| Word | Meaning |
|---|---|
| AWS | Amazon Web Services, a cloud provider. |
| serverless | Cloud code that runs only when called, and costs nothing when idle. |
| Terraform | A tool that builds cloud parts from code. |
| CloudFront | AWS's network that serves web pages fast, over HTTPS. |
| S3 | AWS file storage. |
| API Gateway | The AWS front door for an API. It can limit requests. |
| Lambda | AWS's serverless function: your code runs per request. |
| DynamoDB | AWS's pay-per-use database for small records. |
| Bedrock | An AWS service that runs many companies' models. |
| embedding | A list of numbers for a text's meaning, used by document search. |
| Kubernetes | A system that runs containers on a group of servers. |
| runbook | Written steps for a known job or problem. |

<details>
<summary>More detail (open when you need it)</summary>

> Updated 5 Dec 2026: the summary above reflects the current code; the text below is the original record.

### Two deployments for two jobs

| | Public demo | Enterprise deployment |
|---|---|---|
| Who uses it | anyone with the link (a recruiter, an interviewer) | signed-in employees, by role |
| Data | public AdventureWorks only | company warehouse |
| Shape | static web page + small serverless API | private network, containers, managed database |
| Running time | always on | deployed, evidenced, torn down (for this build) |
| Cost when idle | close to zero | a real daily cost |
| Status | **designed, next** | **designed**; Kubernetes manifests and Docker image built |

Why two: a private, login-protected system cannot be opened by someone you send a link to.
And keeping the full private stack running all month costs money for no one.

### What runs today

* **On a laptop**: `make demo` (a report, pauses at the gate), `make demo-chat Q="..."` (a
  question). All offline with the fake model, or on Bedrock with `--provider bedrock-converse`.
* **Docker**: CI builds the image and runs a full report in it with the fake model.
* **Kubernetes**: manifests for a scheduled report (a **CronJob** that runs to the human gate),
  an approver pod, and storage for checkpoints. They render in CI and were verified on a local
  kind cluster. A CronJob is Kubernetes' timetable: "run this container at 6am on the 1st".

### The public demo (designed)

```mermaid
flowchart LR
    B[Browser] --> CF[CloudFront<br/>CDN, HTTPS]
    CF --> S3[S3<br/>static demo page]
    CF --> GW[API Gateway<br/>rate limits]
    GW --> FN[Lambda<br/>the chatbot]
    FN --> BR[Bedrock Gemma<br/>ap-south-1]
    FN --> DB[(AdventureWorks<br/>read-only, in the package)]
```

* **S3 + CloudFront** serve the page. Serverless parts cost nothing when nobody uses them.
* **API Gateway** limits requests per second per visitor.
* **Lambda** runs the same `chat.ask()` as the laptop.
* **Controls**: a daily cap on questions; a cost kill switch (when the day's budget is hit, the
  API stops answering: fail closed); short answers; a banner saying "demo on public sample data";
  saved example answers that still show when live answers are paused.
* **Budget alarm**: AWS Budgets e-mails when spending on the `project=agentic` tag passes a
  limit.

### The enterprise deployment (designed)

```mermaid
flowchart LR
    U[Employee] --> SSO[Cognito / company SSO<br/>roles]
    SSO --> GW[API Gateway<br/>token check]
    subgraph VPC [Private network, Mumbai, no internet route]
      GW --> ALB[internal load balancer]
      ALB --> ECS[ECS containers<br/>chatbot + report runs]
      ECS --> PG[(RDS Postgres<br/>warehouse replica, RLS,<br/>checkpoints, audit)]
      ECS --> VE[VPC endpoints] --> BR[Bedrock in-region]
      EB[EventBridge schedule] --> ECS
    end
    ECS --> CW[CloudWatch logs, alarms]
```

Each piece, and why:

| Piece | Why |
|---|---|
| Private network (VPC) with no internet route | data and model calls never cross the public internet |
| VPC endpoints for Bedrock, logs, secrets | AWS services reached privately |
| Company single sign-on, roles as groups | who you are decides what you may ask and approve |
| Postgres with row-level security | the database itself filters rows by the user's region |
| Postgres for checkpoints and audit | any container can resume any run; audit in one place |
| EventBridge schedule | the monthly report runs on time, then waits for approval |
| Secrets Manager | database passwords never in code or environment files |
| CloudWatch alarms, SLOs, runbooks | someone is told when it breaks, and knows what to do |
| Terraform | the whole stack is code: reviewed, repeatable, and destroyable |

**SLO** (service level objective): a target such as "95% of answers in under 5 seconds".
**Runbook**: the written steps for a known problem, so whoever is on call can fix it.

### Decision: deploy, record evidence, destroy

For a reference build, the enterprise stack is created with Terraform, exercised, recorded
(screenshots, logs, the evidence of each control working), and destroyed the same day. That
proves it works without paying for idle servers. In a company it would simply stay up.

### Decision: dev and prod differ only by settings

The same Terraform code builds every environment. Only a variables file changes (sizes, names,
which account). If dev and prod are built differently, a test in dev proves nothing about prod.

</details>

Next: [11. Rebuild it in your enterprise](11-rebuild-in-your-enterprise.md)
