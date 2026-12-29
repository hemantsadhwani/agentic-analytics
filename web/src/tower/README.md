# tower: one case on screen

The components behind the control room (`/`), the list (`/cases`) and the case page (`/cases/:id`).
A viewer must see four things without being told: several agents work at once, code checks them, the
work crosses to another team's agent, and it stops for a person.

## Start reading here
1. `../screens/ControlRoom.tsx`: the demo path, from the button to the ticket.
2. `CaseView.tsx`: one case, step by step. The control room and the case page both use it.
3. `useTower.ts`: how often the page asks the service.

## The flow
1. `ReplayStart` starts a run. Its id goes into the address, so a reload keeps it.
2. `CaseCards` shows the run's cases, the biggest miss first. The first one opens below them.
3. The screen reads the case and its board once a second, until the case waits or is closed. `CaseView` draws them.
4. `Decide` sends an approver's decision. After a yes, the reading goes on until the ticket is open.
5. `TicketStep` links to the ticket. When the ticket could not be opened, `SendAgain` sends the same yes again.

## The files
| File | What it is |
|---|---|
| `Drawing.tsx` | The one drawing of the system, as SVG; it lights up where the case is |
| `FitText.tsx` | One line of text in the drawing, pressed together when the computer's font is too wide |
| `parts.ts` | The seven parts of the drawing, and how far a case is in them |
| `Who.tsx` | The labels that say who does a step: code, agent, another team's agent, tool, a person |
| `now.ts` | One sentence that says who is at work now |
| `useTower.ts` | The live reads, and when a case rests |
| `stages.ts` | How far each step is, read from the board |
| `ReplayStart.tsx` | The button "Run tonight's close", and the warm-up link for an approver |
| `CaseCards.tsx` | The cases of a run as cards, and a case's status |
| `CaseView.tsx` | The whole case: what the watcher saw, then the steps below |
| `follow.ts` | Keeps the step at work on screen, and keeps still when a person scrolls |
| `Section.tsx` | The frame of one step: open while it is at work, folded to one line afterwards |
| `Investigation.tsx` | The four agents side by side, the code check, the finding |
| `HandOff.tsx` | The boundary between two teams: the request over A2A and the verdict |
| `Proposal.tsx` | The ticket's draft, the rules, the decision |
| `Decide.tsx`, `DecideForms.tsx` | Approve, edit or reject |
| `useDecision.ts` | Who may decide, and sending the decision |
| `SendAgain.tsx` | The kept yes, sent once more when no ticket was opened |
| `TicketStep.tsx` | The opened ticket with its link, and how it ended |
| `HowItRan.tsx` | Prompts with their hashes, release, cost and trace of the case |
| `FeedbackLine.tsx` | This week's feedback, and the link to Quality |
| `testkit.ts` | For the tests: a fake service that a test can change as it goes |

The plain words for every code the service sends are in `../words.ts`, for this folder and for `../oversight/`.

## Good to know
- **Every moment fits one screen of 1366 x 768,** for a viewer who cannot scroll. A finished step folds to one
  line. `tests/e2e/tower_screenshots.spec.ts` checks it at each moment (the test named `v`).
- **Not every specialist is asked.** Code asks the ones that a case needs. On the board the others wait, and
  afterwards they say "Was not asked this time."
- **The code check has no row of its own on the board.** The page shows it as working when agents have
  reported, none is at work, and the investigation is not finished yet.
- **After a yes the case stands at the wait for a moment.** The second run moves it on. If that run fails, the
  yes is kept, and the service takes it again after two minutes.
- **Feedback is counted by week,** because the service counts it by week.
