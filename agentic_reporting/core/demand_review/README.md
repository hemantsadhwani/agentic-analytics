# Asking the demand agent for a review

The caller's side of the A2A link ([ADR-0036](../../../docs/adr/0036-demand-planning-agent-over-a2a.md)). **A2A** is the open protocol for giving
another agent a job. The other side is [`demand_agent/`](../../../demand_agent/README.md): another team's agent, deployed on its own.

## Start reading here
1. `__init__.py`: `Reviews`, what the page and the control tower call.
2. `client.py`: the A2A calls over plain HTTP.
3. `tower.py`: a review the control tower asks for, without a person.

## The flow
1. A signed-in person asks for a review, or the control tower does, for one series and one month.
2. `client.py` gets a token for exactly one right, and adds the person's own token when a person asks. It sends typed data: no figure and no free text.
3. The agent takes the job and answers at once. `links.py` writes down that this review exists.
4. The page asks again until the state changes. `views.py` turns the job into what the page shows.
5. A verdict that asks people to act waits for a demand planner's signature, never the asker's.

## The files
| File | What it is |
|---|---|
| `__init__.py` | Open, read, list and sign reviews |
| `client.py` | The A2A client: the card, the tokens, the calls |
| `tower.py` | The control tower's own request, scope `review.request.tower` |
| `contract.py` | Our copy of the typed parts. A test compares it with the agent's |
| `links.py` | Our record of each review |
| `views.py` | What the page gets |
| `errors.py` | What can go wrong, in plain words |

Nothing the agent says enters a prompt on this side.
