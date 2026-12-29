# Runbook: the improvement team (ADR-0058)

How to switch the team on, start a run, turn its diagnoses into a pull request, and stop it. Profile `agentic`,
ap-south-1. `<env>` is `dev` or `prod`; every name starts with `aref-<env>`.

**State today (29 Dec 2026):** the AWS half is on dev since today and has never run. The GitHub half still needs
section 2. The switch is off for prod. The proof on real models has not run.
What the team does and why: [its README](../../agentic_reporting/agents/improvement/README.md) and
[ADR-0058](../adr/0058-the-improvement-team.md).

```bash
export AWS_PROFILE=agentic AWS_REGION=ap-south-1 PYTHONIOENCODING=utf-8 MSYS_NO_PATHCONV=1
TF=terraform          # 1.11+
```

## 1. The two halves

```mermaid
flowchart LR
    F[(Feedback files in S3)] --> A[On AWS, every Monday: collect and diagnose]
    A -->|typed diagnoses in S3| G[In GitHub Actions, started by a person: test, fix, gate]
    G --> P[Pull request: a person approves]
```

The first half works as soon as dev is deployed with `improvement_enabled = true`. The second needs section 2.

## 2. Switch on the GitHub half (once)

1. **Name the repository that may read the diagnoses.** In `infra/envs/dev/variables.tf` give
   `improvement_github_subject` a default: the text that the bootstrap already trusts, without the tail
   `:ref:refs/heads/main`.
   ```bash
   $TF -chdir=infra/bootstrap output trusted_subjects
   ```
   You should see two values that start with `repo:hemantsadhwani@`. Take the part before `:ref:`.
2. **Deploy to dev.** The plan has two more resources to add: the role `aref-dev-improve-repair` and its policy.
3. **Give GitHub the role.**
   ```bash
   $TF -chdir=infra/envs/dev output -raw improvement_repair_role_arn
   ```
   You should see `arn:aws:iam::<account>:role/aref-dev-improve-repair`. Put it in **Settings → Secrets and
   variables → Actions → Variables** as `AWS_IMPROVE_ROLE_ARN`. "null" means that step 1 or 2 is missing.
4. **Let workflows open pull requests:** **Settings → Actions → General → Workflow permissions**, tick
   "Allow GitHub Actions to create and approve pull requests". The product approves none by itself: a person reads each.

## 3. A run

**On AWS.** It starts by itself every Monday at 04:00 UTC. To start one by hand:
```bash
ARN=$($TF -chdir=infra/envs/dev output -raw improvement_state_machine_arn)
aws stepfunctions start-execution --state-machine-arn "$ARN" --input '{"run": "by-hand-1"}'
aws logs tail /aws/lambda/aref-dev-improve --since 1h --filter-pattern improvement_step
```
You should see one line for `collect` with the number of failures and groups, and one for `diagnose` with the
number of diagnoses. With no failure in the last seven days there is no second line.

**On GitHub.** **Actions → improve → Run workflow**, branch `main`, with the same run id. A weekly run's id starts
with `weekly-`; the log line shows it. You should see two green jobs and one pull request.

A pull request that a workflow opens does not start CI. Close it and open it again; then the checks run.

## 4. When something is wrong

| What you see | What it means | What to do |
|---|---|---|
| Alarm `aref-<env>-improve-failed` or `-timed-out` | A run on AWS did not end. Nothing is lost | Read the log, then start it again with a new run id |
| `"stopped": "the day's model budget is used up"` | The product's daily budget was reached first | Start it again the next day |
| `this run left no diagnosis` in the workflow | A wrong run id, or no group got a diagnosis | Read the `diagnose` line of that run |
| `Not authorized to perform sts:AssumeRoleWithWebIdentity` | The role does not trust this repository or branch | Section 2, steps 1 to 3. The workflow runs on `main` only |
| No pull request, and the job says it may not create one | The setting of section 2, step 4 | Tick it, run the workflow again |

## 5. Stop it

- **The GitHub half** runs only when a person starts it. Remove the variable `AWS_IMPROVE_ROLE_ARN` to stop it for good.
- **The AWS half, at once:** `aws lambda put-function-concurrency --function-name aref-dev-improve --reserved-concurrent-executions 0`.
  The Monday run then fails and its alarm rings.
- **For good:** `improvement_enabled = false`. That deletes resources, so the plan guard stops the deploy. A person
  reads the plan and applies it by hand.

## 6. Cost

- **Idle:** two alarms, about $0.20 a month together.
- **A run:** the models of the AWS half spend from the product's one daily budget ($0.20 on dev). A real run is not
  measured yet.
- **The proof** (`python -m eval.improvement_proof --max-usd 1.00`) stops at its limit. It needs a clean commit and runs once.
