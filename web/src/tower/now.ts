// One sentence that says who is at work now, and on what, so no screen ever shows only a spinner.
import type { Board, Case, Step } from "@/api/tower";
import { whyClosed } from "@/words";
import { brokenRow, saidYes, specialists } from "./stages";

const NOW: Record<Exclude<Step, "investigate">, string> = {
  open: "Code opened this case. The agents start next.",
  review: "The forecast team's agent is checking its forecast.",
  propose: "The action agent is writing the ticket.",
  rules: "Code is checking the ticket against the rules.",
  wait_for_person: "The agents have finished. A person decides what happens next.",
  act: "The person said yes. The ticket tool is opening the ticket.",
  close: "This case is closed.",
};

/** What happens in the case now, or how it ended. */
export function nowSentence(one: Case, board: Board | null): string {
  if (one.closed_as) return (one.closed_as === "stopped_by_limit" && whichLimit(board)) || whyClosed(one.closed_as);
  if (saidYes(one)) return brokenRow(board)?.step === "act" ? "The person said yes, but the ticket is not open yet." : NOW.act;
  return one.status === "investigate" ? investigating(board) : NOW[one.status];
}

/** The service's own sentence about the limit, which it leaves in the case's first step. */
function whichLimit(board: Board | null): string {
  const limit = board?.rows.find((row) => row.step === "open")?.found;
  return limit ? `${limit} So the agents did not start.` : "";
}

const list = (names: string[]) => (names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names.at(-1)}`);

function investigating(board: Board | null): string {
  const lanes = specialists(board);
  const working = lanes.filter((row) => row.state === "running").map((row) => row.label);
  if (working.length > 1) return `${working.length} agents are working at the same time: ${list(working)}.`;
  if (working.length === 1) return `One agent is still working: ${working[0]}.`;
  const begun = lanes.some((row) => row.state !== "waiting");
  return begun ? "The agents have reported. Code checks every number before the finding is shown." : "The agents are starting.";
}
