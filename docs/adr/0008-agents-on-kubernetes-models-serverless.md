# 8. Where do the agents run, and where do the models run?

**In one line:** Agents run as containers on Kubernetes. Models are a pay-per-call cloud service.

> **What runs today (23 Dec 2026):** dev and prod run the same container images on AWS Lambda, which costs
> nothing when idle (ADR-0029). No Kubernetes cluster is running.
> Checkpoints on AWS are in DynamoDB, not Postgres (ADR-0024).

> `infra/demo/`, named below, was the first demo stack. The code was removed on 29 Dec 2026; the last commit that held it is fbe6688.

> The Kubernetes files (`deploy/k8s/`) and the image they used (the root `Dockerfile`) were removed on 29 Dec 2026; the last commit
> that held them is d6859a0. Where this page says that the files exist or run, read it as the state before that day.

## The problem
We have two kinds of agent work: weekly reports and a live chatbot.
Today the chatbot is one cloud function with a 29-second limit.
A company needs one place for both, with each team kept apart.
And the business code must not depend on one cloud's agent product.

## What we chose

```mermaid
flowchart LR
    A[Weekly report job] --> C[Kubernetes cluster in our own network]
    B[Chatbot service] --> C
    C --> D[Our provider gateway]
    D --> E["Models on Bedrock, pay per call"]
    C --> F[Postgres for saved run state]
```

- Agents are small containers. The same files run on a laptop cluster or on AWS.
- Models stay serverless. No GPU machines until we host a model ourselves.
- The approval pause stays inside the run's saved state. No workflow engine is needed yet.
- Saved state moves from a SQLite file to Postgres in the cluster.
- One shared cluster. Each team gets its own namespace, not its own cluster.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| AWS's managed agent platform (AgentCore) | Every part is an AWS-only API; leaving costs more than staying |
| Amazon ECS | Containers move; its task and service setup does not |
| Cloud functions for everything | 15 minutes at most, 29 s behind the gateway; kept for the public demo |

## What it cannot do yet
- Nothing here is deployed yet. The cluster has not been built.
- A cluster costs about $0.28 an hour, about $205 a month, while it is on.
- We must build sign-in, policy and memory ourselves.

## Try it
```
git show d6859a0:deploy/k8s/README.md
```
The files are in that commit only: what each one ran, and how a paused report was approved.

## In short
> "Agents are containers on Kubernetes, so the business logic is not tied to one cloud's
> agent API. Models stay serverless on Bedrock behind our own gateway, so there are no GPU
> nodes. A four-hour evidence session costs about $1.20."

## New words
| Word | Meaning |
|---|---|
| agent | A program that uses a model to do a task in steps |
| container | A packed app with everything it needs, that runs the same anywhere |
| Kubernetes (EKS on AWS) | Open software that runs many containers on a group of machines |
| cluster | The group of machines Kubernetes manages |
| namespace | A walled-off part of a cluster for one team |
| serverless | You pay per call; nothing runs while idle |
| GPU | A chip for running models fast; costly to keep on |
| Bedrock | The AWS service that runs models for us |
| gateway | Our one door for every model call |
| Postgres, SQLite | A database server, and a database in one file |
| workflow engine | A tool that runs many-step jobs; not needed yet |
| ECS | AWS's own container runner, which works only on AWS |
| API | A way for one program to call another |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**Status:** accepted · 2026-11-26 · nothing below is deployed yet (see "Evidence")

**Original title:** ADR-0008: Agents run as containers on Kubernetes; models stay serverless behind the provider gateway

### Context
The assistant has two kinds of agent work:

* **Scheduled reports** (built): fixed steps, weekly, paused at a human gate (ADR-0003).
  Today: a k8s CronJob plus an approver pod, verified once on a local kind cluster
  (`deploy/k8s/README.md`).
* **The analytics chatbot** (built, ADR-0006): interactive, multi-turn, one session per user.
  Today: one Lambda behind API Gateway and CloudFront (`infra/demo/`), with a 29 s ceiling set by
  API Gateway. A clarify → SQL → check → answer turn can approach it.

The enterprise build needs one place to run both: per-tenant isolation, SSO, policy on tool calls,
shared state, traces. It must not tie the business logic to one cloud's agent APIs. Four options:

| Option | What it is | Why not / why |
|---|---|---|
| Amazon Bedrock AgentCore | managed agent platform: microVM per session, Gateway (APIs → MCP), Memory, Identity, Cedar policy, Observability | Strong fit for interactive sessions, but every one of those parts is an AWS-only API. Leaving costs more than staying. **Rejected.** |
| Amazon ECS | AWS's container scheduler | Containers are portable; ECS task definitions, services and scaling are not. **Rejected.** |
| Lambda for everything | functions behind API Gateway | Fine for the public demo; 15 min max, 29 s behind API Gateway, no long sessions, no shared in-process state. **Kept for the public demo only.** |
| **Kubernetes (EKS on AWS)** | the open container platform; same manifests on any cluster | Portable, one cluster serves many teams, manifests already exist. **Chosen.** |

### Decision
**1. Agents are containers on Kubernetes.** On AWS that is EKS in our own VPC. The chatbot is a
`Deployment` with a `Service` and an ingress; the weekly report stays a `CronJob`; approvals stay
with the approver. Nothing in `agentic_reporting/` imports a cloud SDK for hosting.

**2. Models stay serverless.** Bedrock serves them (default `google.gemma-3-12b-it`, fallback
`deepseek.v3.2`, ADR-0004 and `eval/model_bench.py`), in-region, through `agentic_reporting/core/providers/`.
The AWS library retries a throttled call with backoff, inside the time limits of `aws_clients.py`; the
daily budgets are in `demo_api.py` and `chat_limits.py`. Going on with the fallback model when the first
one is throttled is **designed, not built**. At
several-team scale it becomes a shared in-cluster service (our own, or a LiteLLM proxy in front of it).

**3. No GPU nodes.** Agent pods wait on the model API and on SQL; they are small CPU pods on Graviton.
A GPU node pool is added only if we host a model ourselves (vLLM for private mode, self-hosted
embeddings, our own fine-tuned weights). Then it is tainted for model-serving pods only, uses the NVIDIA
device plugin, and Karpenter scales it to zero when idle.

**4. Scheduling and approval stay inside the cluster.** CronJob → LangGraph `interrupt()` → approver.
The gate lives in the graph and its checkpoint, not in an orchestrator, so no workflow engine is needed
today. If pipelines grow (many steps, parallel branches, several teams), the next step is
**Argo Workflows** (CNCF, runs as k8s objects, has a `suspend` step for approvals). Prefect was
considered and not chosen: it adds its own server and database for nothing this repo needs. Work that has
no always-on cluster (a nightly job on a short-lived VM) may use a cloud workflow service; that is outside
this repo.

**5. The checkpoint store moves to Postgres.** Pods are rescheduled; a SQLite file on one volume is a
single point of loss and blocks more than one replica. LangGraph's Postgres checkpointer replaces
`SqliteSaver` in cluster mode (RDS on AWS; any Postgres elsewhere). SQLite stays the local default.

**6. Shared cluster, one namespace per team.** RBAC, NetworkPolicies (default deny), ResourceQuotas,
Pod Security "restricted" (the pods already run non-root with a read-only root filesystem). A second
project or team gets a namespace, not a cluster.

#### Keeping the platform portable
The lock-in that is left lives in the add-ons around the cluster. Each is chosen to stay portable:

| Concern | AWS-only choice avoided | Choice |
|---|---|---|
| User sign-in | Cognito APIs in app code | OIDC only; any provider (Keycloak, Okta, Entra ID) |
| Pod → AWS access | keys in env vars | EKS Pod Identity, confined to the infra layer |
| Policy on tool calls | AgentCore Policy | Cedar evaluated in our own code (Cedar is open source); Kyverno or OPA for cluster rules |
| Agent memory / state | AgentCore Memory | Postgres (+ pgvector for embeddings) |
| Secrets | Secrets Manager calls in code | External Secrets Operator → a k8s Secret the app reads |
| Traces | X-Ray SDK | OpenTelemetry collector; backend is a config choice |
| Tools | AgentCore Gateway | our own MCP server |
| Ingress | controller-specific annotations | Gateway API where the controller supports it |

### Consequences
* We own identity wiring, policy, memory and the gateway that AgentCore would have given us. That is
  more work, and it is the work an enterprise platform team does.
* The cluster costs money while it is up, so it follows deploy → record evidence → destroy. The
  public demo stays on Lambda + CloudFront because it must be up at all times and costs almost nothing idle.
* The same image and manifests run on kind (laptop), EKS, or any other conformant cluster.

### Cost (ap-south-1, on-demand, AWS Price List API, 26 Nov 2026)

| Item | $/hour | ~$/month if left on |
|---|---|---|
| EKS control plane (standard support) | 0.100 | 73 |
| 2 × t4g.medium nodes | 0.045 | 33 |
| NAT gateway (one, plus $0.056/GB) | 0.056 | 41 |
| Application Load Balancer (plus LCUs) | ~0.024 | ~18 |
| RDS Postgres db.t4g.micro, single-AZ (plus storage) | 0.021 | 15 |
| ~5 public IPv4 addresses | 0.025 | 18 |
| EBS, ECR, logs | ~0.010 | ~7 |
| **Total** | **~0.28** | **~205** |

Bedrock is per call and small (benchmark: $0.00058 per report on the default model). A 4-hour
evidence session costs about $1.20. A second namespace costs at most one more node, not a second cluster.

### Evidence (to record when built)
Nothing here is built on EKS yet. The resume says "deployed on Kubernetes (EKS)" only after:
1. `terraform apply` of the cluster, node group, RDS and ingress, then `kubectl apply -k`.
2. A chatbot turn served from the cluster, with its trace in the OpenTelemetry backend.
3. A report paused by the CronJob, the pod deleted, and the run resumed from the Postgres checkpoint.
4. A NetworkPolicy test: a pod in another namespace cannot reach the chatbot or the database.
5. A Cedar policy denial on a tool call, logged in the audit record.
6. `terraform destroy`, with the bill for the session recorded.

</details>
