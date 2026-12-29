# Runbook: tickets and Jira (ADR-0055)

How to turn Jira on and off, change its token, act when Jira is down, and find a ticket from a case and
back. Profile `agentic`, ap-south-1. `<env>` is `dev` or `prod`; every name starts with `aref-<env>`.

**State today (29 Dec 2026):** on dev and live on prod since today, both with Jira. Tickets were opened in the real Jira from
both, each after an approver's yes ([dev](first_deploy_of_the_tower.md#record), [prod](prod_and_deploys.md#record-the-move-of-29-dec-2026)).

```bash
export AWS_PROFILE=agentic AWS_REGION=ap-south-1 PYTHONIOENCODING=utf-8 MSYS_NO_PATHCONV=1
PY=.venv/Scripts/python.exe
```

## 1. Turn Jira on

**1. The secret.** Its name is `aref-<env>-jira`. Its value is one JSON object. Make it by hand in the
Secrets Manager console, never in Terraform, a file or a chat:

```json
{"site": "https://<yours>.atlassian.net", "email": "<who signs in>", "token": "<API token>", "project": "SCT"}
```

The token comes from id.atlassian.com, under Security, API tokens. That account must be allowed to create
issues in the project. The project must have the issue type `Task`.

**2. The switch.** On dev, in `infra/envs/dev/variables.tf`: set `tickets_enabled` to `true` and `jira_secret_name` to
`aref-dev-jira`, then release as usual. On prod, two GitHub variables: `PROD_TICKETS` is `true` and `PROD_JIRA_SECRET_NAME`
is `aref-prod-jira`, then promote the same release ([the order](prod_and_deploys.md), part H). No new permission is needed.

## 2. Check it

```bash
JIRA_SECRET_ID=aref-<env>-jira $PY -m agentic_reporting.agents.action.jira_check
```

It reads the project and changes nothing. It prints one line:

| It prints | What to do |
|---|---|
| `Jira reachable, project SCT found` | Nothing. It works |
| `Jira refused the sign-in ...` | The token or the e-mail is wrong, or the token has ended. Section 4 |
| `Jira answers, but this account does not see the project ...` | Correct `project`, or give the account access |
| `Jira is not working just now ...` | Look at status.atlassian.com, then run it again |
| `The Jira secret is not the JSON object ...` | Correct the value; compare it with section 1 |
| `The Jira secret could not be read ...` | The name is wrong, or your AWS profile may not read it |
| `Jira is off ...` | `JIRA_SECRET_ID` is not set in this window |

## 3. Turn Jira off

On dev, set `jira_secret_name` to `""` in `infra/envs/dev/variables.tf` and release. On prod, delete the GitHub variable
`PROD_JIRA_SECRET_NAME` and promote the same release. New tickets then go to the
built-in store. The function loses its right to read the secret, and nothing is deleted.

- An open Jira ticket stays in Jira. The case page no longer sees how it ends.
- A ticket that was begun in Jira and not finished does not move to the built-in store. Turn Jira on again and
  send the yes once more. Until then a live case stays on the Approvals page with its yes. A replay case is
  deleted after 7 days.

`tickets_enabled = false` (on prod: `PROD_TICKETS` unset) removes the whole function. That deletes resources, so the plan guard stops the
deploy: read the plan and apply it by hand (`prod_and_deploys.md`).

## 4. Change the token

1. Make a new token at id.atlassian.com.
2. Put the whole JSON object with the new token into the secret, in the Secrets Manager console.
3. Run the check of section 2. The function reads the secret on every call, so no deploy is needed.
4. Delete the old token at id.atlassian.com.

If a token was seen by somebody, do step 4 first. Tickets then wait until step 2 is done.

## 5. When Jira is down

**What people see.** The approver's yes is kept. The case has no ticket, and the board says "Jira does not
answer" or "Jira is not working just now". Nothing is lost, and no second ticket is opened later.

**What to do.** Wait until Jira works. Two minutes after the yes, the case is on the Approvals page again.
Send the same decision once more. A different decision is refused: the first one counts.

**If a yes was half done.** The function may have died after Jira took the order. The next try looks for
the issue by its label and uses it. You need to do nothing.

**Look at the errors.**

```bash
aws logs tail /aws/lambda/aref-<env>-tickets --since 1h
```

The log names the kind of an error. It never holds the token or the e-mail address.

## 6. From a case to its ticket, and back

| You have | You want | How |
|---|---|---|
| A case | Its ticket | The link on the case page |
| A case, and the page does not work | Its Jira ticket | Search in Jira: `labels = "case-C-0123456789"` |
| A Jira ticket | Its case | The link "Open the case ..." in the text, or the label `case-...` |
| A built-in ticket `T-0123456789` | Its case | The same number: `C-0123456789` |
| All tickets from replays | | Search in Jira: `labels = replay` |

## 7. How a ticket ends

- **Jira:** close the issue and add one label: `cause-confirmed`, `not-the-cause` or `no-action-needed`.
  The product asks Jira when somebody opens the case page, at most once a minute for each ticket. An issue
  that is closed without one of the labels has no outcome.
- **Built-in store:** an approver picks the outcome on the case page.

## 8. The limits

`specs/tickets.yaml` holds them: 20 tickets a day, at most 5 of them in Jira. The day starts at 00:00 UTC.
The same file lists who may get which ticket.

- **After 5 Jira tickets** nothing is refused. Tickets go to the built-in store, and the ticket on the case
  page says "Jira's limit of 5 tickets a day was reached, so the built-in store was used."
- **After 20 tickets** a new case is closed as "refused by rules". A case that an approver had already said
  yes to still gets its ticket.

## 9. Who may open a ticket

One role: the tower's step function. Its name is in the function's variable `TICKETS_WRITERS`, which
Terraform fills from `local.tickets_writer_roles` (`infra/modules/app/tickets.tf`). The chat's role may only
read how a ticket is doing. Do not add it to the list.

**The board says "Only the step after an approver's yes may open a ticket."** Then the role that asked is not
on the list. See which one it was:

```bash
aws logs filter-log-events --log-group-name /aws/lambda/aref-<env>-tickets --filter-pattern '"refused for"'
```

If it is the tower's role, the list is wrong: correct the local and release. An empty list lets nobody open a
ticket. If it is another role, find out why it asked. The approver's yes is kept; section 5 says how to try
again.

## 10. What exists when it is on

| Resource | Name | What it is for |
|---|---|---|
| Lambda | `aref-<env>-tickets` | The tickets MCP server. The chat's own package with another handler |
| Function URL | of that function | Asks for an AWS signature (`AWS_IAM`) |
| Role | `aref-<env>-tickets` | The only role of the product that may read the Jira secret |
| State table | kinds `ticket`, `ticket_claim`, `ticket_count`, `ticket_poll` | The tickets, who holds a key, today's count, when Jira was last asked |

Cost when idle: $0.40 a month for the secret, and nothing for the function.
