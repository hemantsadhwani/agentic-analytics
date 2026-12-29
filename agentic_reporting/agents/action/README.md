# The action agent: one ticket, after a person's yes

It drafts one ticket for a case of the Sales Control Tower, checks it, and opens it once an approver
agrees ([ADR-0055](../../../docs/adr/0055-one-action-behind-an-approval.md)). A model writes the words.
Code does everything else.

## Start reading here
1. `propose.py`: how a ticket is drafted and checked.
2. `desk.py`: what an approver can do.
3. `ticket_opening.py`: how one case gets one ticket, even after a crash.

## The flow
1. `propose` lets code pick the ticket; the model writes a title and at most three sentences.
2. `check_rules` checks six rules. A broken rule closes the case before a person is asked.
3. An approver decides on the page: `desk.decide` writes the audit row, the case and the feedback.
4. A yes starts the second run. `act` calls the tool `open_ticket` over MCP (the open protocol for tools).
5. The tickets server opens the ticket in Jira or in the built-in store. Its outcome comes back later.
   Past five Jira tickets a day it uses the built-in store, and the ticket says so (`note`).

## Who may open a ticket
One role: the tower's step function. The service may only read how a ticket is doing.

- Both tools share one address, and AWS cannot tell them apart. So `tickets_lambda.py` checks the role that
  AWS names in each call against the list `TICKETS_WRITERS`. An empty list lets nobody write.
- The right to call the function covers its address only, never a direct call (`tickets.tf`). In a direct
  call the caller could write any role into the event.
- A refusal is a plain tool error. The log keeps the tool and the role, never the ticket's text.
- In process (a local run, the tests, the eval) there is no network between, and the caller may write.

## The files
| File | What it is |
|---|---|
| `agent.yaml` | What the agent is, may use and is tested on |
| `prompts/ticket.md` | The one prompt |
| `evals/cases.json` | 16 cases; `python -m eval.action_eval --fake` runs them |
| `propose.py` | The small LangGraph workflow: draft, check, at most one repair |
| `facts.py` | What a ticket may say, and code's own words when a draft is refused |
| `draft_check.py` | The check of a draft: numbers, dates, side, cause words, length |
| `rules.py` | The six rules before a person is asked. Owners and daily limits: `specs/tickets.yaml` |
| `act.py` | Opens the ticket of an approved case |
| `desk.py` | The work behind the decision, dismiss, approvals, audit and outcome routes |
| `signals.py` | What a decision leaves behind: the audit row and the feedback record |
| `tickets_contract.py` | The shapes of the two tools, and what a ticket store must do |
| `tickets_client.py` | The caller's side: the two tools as plain functions |
| `tickets_server.py` | The MCP server with the two tools |
| `tickets_lambda.py` | The server as an AWS Lambda function; checks which role asks |
| `ticket_opening.py` | One key, one ticket; which store opens it; the built-in store |
| `ticket_items.py` | What the state table keeps about tickets |
| `tickets_jira.py` | The Jira store: issues, labels, status |
| `jira_client.py` | HTTP to Jira: sign-in, time limits, careful retries |
| `jira_check.py` | One command that says whether Jira works |

Jira on and off, the token, and what to do when Jira is down:
[the runbook](../../../docs/runbooks/tickets_and_jira.md).
