# oversight: how a person checks the agents

The parts of three screens (Approvals, Agents, Quality), and the thumbs under an answer.

## Start reading here
1. `../screens/Approvals.tsx`: what waits for a person, and the audit trail.
2. `words.ts`: the plain words for every code the service sends.

## The flow
1. A screen in `../screens/` asks the service through `../api/tower.ts`.
2. `Loaded` shows that it loads, is refused or is empty. When there is data, the screen passes it to a part here.
3. The part draws the data and turns codes into words. It computes no number.
4. A decision is made on the case page. Approvals only links to it.
5. A thumb goes back as one feedback record, with the id the service gave.

## The files
| File | What it is |
|---|---|
| `words.ts` | Plain words for ticket kinds, rules, decisions, reasons, signals, patterns and ways to talk |
| `WaitingTicket.tsx` | One proposed ticket that waits for a person |
| `AuditTable.tsx` | Every decision: when, who, what and why |
| `AgentCard.tsx` | One agent: its job, pattern, tools, test, last 24 hours, limits, models and prompts |
| `ScoreTable.tsx` | Each agent's score in each release, against its pass mark |
| `FeedbackWeeks.tsx` | How often each signal was given in each week |
| `ImprovementNotes.tsx` | What the improvement team proposed, with the pull request |
| `PlantedFaults.tsx` | The proof of the improvement team, with the pass marks set before the run |
| `Thumbs.tsx` | Thumb up or down. For an answer the id is its trace id, for a case the case id |

An answer without a trace gets no thumbs, because the service would not know which answer is meant.
