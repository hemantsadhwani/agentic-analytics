// Words for the codes of a long investigation (agentic_reporting/long_investigation/views.py).
import type { Tone } from "@agentic/console-kit/status-pill";
import type { LongJob } from "@/api/long";

export const STATUS: Record<LongJob["status"], { label: string; tone: Tone }> = {
  queued: { label: "Starting", tone: "neutral" },
  running: { label: "Running", tone: "neutral" },
  waiting: { label: "Waiting for an approver", tone: "warn" },
  approved: { label: "Approved", tone: "good" },
  rejected: { label: "Rejected", tone: "bad" },
  cancelled: { label: "Stopped by you", tone: "neutral" },
  expired: { label: "Nobody decided in time", tone: "neutral" },
  stopped: { label: "Stopped", tone: "warn" },
  failed: { label: "Failed", tone: "bad" },
};

const DOING: Record<string, string> = {
  choose: "Choosing the next tests",
  test: "Running the tests",
  write: "Writing the answer",
  ask: "Checking the answer",
};

const ENDED: Record<string, string> = {
  goal: "one part explains the change, and its inside was measured too",
  budget: "the budget was used up",
  nothing_new: "three rounds brought nothing new",
  nothing_left: "there was nothing left to measure",
  rounds: "the most rounds were run",
  time: "the longest running time was reached",
  no_change: "the number did not change between the two periods",
  no_parts: "the parts of this number do not add up, so no part can explain it alone",
};

/** One line on where the job is, or why its rounds ended. */
export function whereItIs(job: LongJob): string {
  if (job.status === "queued") return "It starts in a moment.";
  if (job.status === "running") return `Round ${job.round}: ${DOING[job.doing ?? ""] ?? "Working"}.`;
  if (job.decision && job.status === "waiting") return "Decided. It finishes in a moment.";
  if (job.why) return job.why;
  const why = ENDED[job.rounds_ended ?? ""];
  return why ? `${job.round} ${job.round === 1 ? "round" : "rounds"}; then ${why}.` : "";
}
