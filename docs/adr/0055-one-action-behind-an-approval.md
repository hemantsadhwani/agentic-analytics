# 55. What may the agents do outside the product?

**Status:** Decided and built on 29 Dec 2026 (`agentic_reporting/agents/action/`). On dev and live on prod since 29 Dec 2026. Real models drafted tickets on both, and an approver's yes opened tickets in the real Jira ([dev](../runbooks/first_deploy_of_the_tower.md#record), [prod](../runbooks/prod_and_deploys.md#record-the-move-of-29-dec-2026)).

**Changed on 29 Dec 2026, after the first run on real models (on dev).** The model writes less than this page first said. It writes the title and the opening. Code writes the sentence about the part and the ask.
- **What was seen:** five tickets were read. Four said something untrue, and every number in them was one of the facts. An example: "The Reseller split fell by 245 units, more than the whole change." The part fell by 229 of 245 units.
- **Why:** the prompt held an example sentence about a part, and the model copied it into every ticket. The number check cannot see a right number in a false sentence. The offline tests use a scripted model, so they did not show it.
- **What changed:** code writes "The Reseller channel fell by 229 units from the month before, 93.5% of the change." A part without a name in the data ("NA") gets no sentence. The check now refuses a draft that writes about a part or asks for something. The five cases are in the eval set.
- **Seen the same evening on dev:** four tickets of a June 2013 replay were read, and each sentence about a part was true. The release gate then asked the real model 7 action questions and refused the release at 6 of 7: the prompt said "at most 1" sentence for the opening, and the model wrote two. It says "exactly one short sentence" now, and the model passed all 21 action cases in two runs ([the record](../runbooks/first_deploy_of_the_tower.md#record)).
- **A new reason code** for an edit or a rejection: `wrong_fact`, "A fact is wrong".

The same day a ticket was opened in the real Jira from dev, after an approver's edit, and its outcome came back.

**In one line:** One thing: open a ticket, through one tool, after rules in code and an approver's yes.

## The problem
The product explains a change, and then it stops. Somebody must still tell the right team.
An agent that can act can also act wrongly. An order hidden in a document must never become a ticket.

## What we chose

```mermaid
flowchart LR
    F[Checked finding and review] --> C[Code picks the ticket and its owner]
    C --> M[Model writes the title and up to 3 sentences]
    M --> K[Code checks numbers, words, length]
    K --> R{Rules in code}
    R -- broken --> X[Closed, with the reason]
    R -- passed --> P{Approver}
    P -- yes, or yes with an edit --> T[Tool opens one ticket]
```

- **Code picks the ticket; a model only writes the words.** The model holds no tool.
- **Rules come before the person.** So an approver never sees a ticket that is not allowed.
- **An approver says yes, no, or yes with an edit** and a reason code. Each writes one audit row.
- **One MCP tool writes, and only the act step may call it.** The tool itself refuses every other role. The case id is its key, so a repeat opens no second ticket.
- **Two stores, one interface:** a built-in one, and Jira, a common ticket system. Jira stays off until its secret exists.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| The agent calls the ticket tool itself | Then a planted order could open a ticket. Attacks still get through our text guards (numbers below) |
| Act first, and let people undo it | The other team has already read it |
| Only a built-in store | It proves nothing about a real outside system |
| Only Jira | The product would not run without an outside account |

## What it cannot do yet
- How often a real model's draft passes the check is not measured.
- On dev and on prod the tower's own role opened tickets. That the tool refuses every other role was tested offline only.
- The chat service may write to the whole state table, and the built-in tickets are in it. So the check guards Jira and the tool, not that table.
- The rules find a person's name only after a title or a greeting ("Dr. Miller", "Dear Jane"). Code cannot tell a bare name from a product.
- Jira's status is polled. Jira does not call us when a ticket is closed.
- The rules cannot tell whether a true ticket is worth somebody's time. The approver can.

## Try it
```
python -m pytest tests/agents/action
python -m eval.action_eval --fake
```
The first runs a case to a ticket in a small Jira on your computer. The second drafts 21 tickets with scripted writers.

## In short
> The agents may do one thing outside the product: open a ticket. Code decides which ticket and for whom. A model writes three sentences, and code checks them. Rules run first, then an approver decides, and one tool opens it once. The model never holds the tool, so nothing it reads can make it act.

## New words
| Word | Meaning |
|---|---|
| approver | A signed-in person with the role to say yes |
| allow-list | The only values that are accepted; everything else is refused |
| idempotency key | A name for one request, so that sending it twice does it once |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**Which ticket** (`choose_ticket` in `workflows/tower/records.py`; the first match wins):

| The case | The ticket | Its owner |
|---|---|---|
| A data gap | `data_gap` | the data team |
| The demand agent's verdict is `re_evaluate` ("raise at the next model review") | `model_review` | demand planning |
| One part holds most of the change | `sales_change` | the region's sales manager |
| Nothing stands out | none | the case closes as `no_action` |

**The tools.** `open_ticket(case_id, kind, owner, title, body, idempotency_key)` gives `ticket_id, url, backend, note`. `ticket_status(ticket_id)` gives `status, outcome`.

**The rules:** allowed kind, allowed owner, one ticket for each case, a daily limit, no personal data, safe text (`prompt_guard`). The owners and the limits are in `specs/tickets.yaml`.

**The two limits.** After 20 tickets in a day, the rules refuse a new case. After 5 Jira tickets nothing is refused: tickets go to the built-in store, and the ticket and its case say why (`note`).

**Who may write.** The write right sits in one place: the tower's step role. Two roles may call the tickets function, that one and the chat service, which reads the status. Both tools share one address, and AWS cannot tell them apart. So the function checks the role that AWS names in the event (`requestContext.authorizer.iam.userArn`) against the list `TICKETS_WRITERS`. An empty list, or a caller without a proper role, opens nothing. Both roles may call the function through its address only (`lambda:InvokedViaFunctionUrl`). In a direct call the caller would write the event, and could name any role in it.

**The model's draft.** Code also checks the dates and the side: "over" is refused when sales were under. A draft that fails twice is not used. Code then writes the ticket, and the case keeps the reason (`draft_refused`).

**One ticket, also after a crash.** The key is written before Jira is called and holds for 90 seconds. After that, the next call looks in Jira for the label `case-<case id>`. It opens an issue only when there is none.

**When Jira is down** the case keeps its yes and has no ticket. After two minutes it is on the Approvals page again, and the same yes tries again.

**A replay and Jira.** A replay case may reach Jira, but only after an approver's decision, and at most 5 tickets a day. Its title starts with "[Replay]" and it carries the label `replay`. A visitor may press the replay button. A visitor never decides, so a visitor never causes a ticket.

**An edit** needs one of the six reason codes of `core/feedback_record.py`: `wrong_fact`, `wrong_emphasis`, `wording`, `hedging`, `too_long`, `missing_point`.

**The outcome** of a closed ticket: `cause_confirmed`, `not_the_cause` or `no_action_needed`. It goes to the feedback record ([ADR-0056](0056-one-feedback-record.md)).

**Why text guards are not enough.** On the sealed attack set, 9 of 34 attacks on the real models still won, 26.5% ([evidence](../evidence/redteam.md)). So we do not count on them here: the model that reads text holds no tool.

**Why a model may write the text.** The demand agent already writes notes of at most three sentences under the same kind of check. 14 of 14 passed on the first try ([evidence](../evidence/a2a_demand_agent.md), section 5). Ticket texts are not measured yet.

</details>
