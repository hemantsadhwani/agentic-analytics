# Workflows

A **workflow** here is work that starts by itself and goes through several agents, with a person at the end.
There is one: [`tower/`](tower/README.md), the Sales Control Tower.

## The flow
1. New sales data, or the replay button, starts a look at one month.
2. Code compares it with the forecast. A miss opens a case.
3. The investigation team explains it, and the demand agent reviews the forecast.
4. The action agent drafts one ticket. Rules in code check it.
5. A person decides. A yes starts a second, short run that opens the ticket.

## Agent or workflow?
An agent's own steps live in its folder under [`../agents/`](../agents/README.md), as a LangGraph graph in one process. A workflow lives here when it must
survive a crash, or wait for a person for days. Then AWS Step Functions runs the steps, and the record waits in the state table.
Why: [ADR-0053](../../docs/adr/0053-sales-control-tower.md).

Start reading at [`tower/README.md`](tower/README.md), or follow one case: [start here](../../docs/guide/start_here.md).
