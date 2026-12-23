// Who did each step of an answer: code, a guardrail, a tool or a named model. The same step can
// be done by a model for one question and by code for the next (write_sql, write_answer), so the
// finished answer's tags are read from its own trace, never guessed from the step's name.
import type { Step } from "@/agui/run";
import type { Trace } from "./model";
import { formatNumber } from "@agentic/console-kit/format";
import { STEP_DOER, modelLabel } from "./labels";

/** For each step, the names of the models called inside it; null when the trace does not line up
 *  with the steps (then the page says nothing rather than guess). */
function modelsPerStep(steps: Step[], trace: Trace | undefined): string[][] | null {
  if (!trace) return null;
  const found: { name: string; plain: boolean; models: string[] }[] = [];
  let open = false; // inside a step
  for (const s of trace.spans ?? []) {
    if (s.depth === 1) {
      open = s.kind !== "agent" && s.kind !== "model";
      if (open) found.push({ name: s.name, plain: s.kind !== "tool", models: [] });
    } else if (open && s.kind === "model") {
      found.at(-1)!.models.push(modelLabel(s.name));
    }
  }
  // a tool's span has the tool's name, not the step's: only its place can be compared
  const same = found.length === steps.length && found.every((f, i) => !f.plain || f.name === steps[i]!.name);
  return same ? found.map((f) => [...new Set(f.models)]) : null;
}

/** Step id to its tag. Without a trace (a run still going) only the steps that always have the
 *  same doer get one. An investigation gets none: its agents' steps overlap and its trace is cut
 *  short, so only some could be tagged, and "Code" alone would hide the model calls. Its run
 *  board says which agent uses a model. */
export function stepDoers(steps: Step[], trace?: Trace): Map<number, string> {
  const doers = new Map<number, string>();
  if (steps.some((s) => s.agent)) return doers;
  const models = modelsPerStep(steps, trace);
  steps.forEach((s, i) => {
    const doer = STEP_DOER[s.name] ?? (models ? models[i]!.join(", ") || "Code" : undefined);
    if (doer) doers.set(s.id, doer);
  });
  return doers;
}

/** "Agent workflow · 8 steps · 2 model calls": the count of calls is the trace's own. */
export function workflowSummary(steps: Step[], trace?: Trace): string {
  const plural = (n: number, word: string) => `${formatNumber(n)} ${word}${n === 1 ? "" : "s"}`;
  const parts = ["Agent workflow", plural(steps.length, "step")];
  if (trace) parts.push(plural(trace.model_calls ?? 0, "model call"));
  return parts.join(" · ");
}
