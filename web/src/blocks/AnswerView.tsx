import { useId } from "react";
import { Loader2 } from "lucide-react";
import type { RunSnapshot, SubAgent } from "@/agui/run";
import { StatusPill } from "@agentic/console-kit/status-pill";
import { Thumbs } from "@/oversight/Thumbs";
import { BlockList } from "./BlockList";
import { StepTree } from "./components/StepTree";
import { WorkflowPanel } from "./components/WorkflowPanel";
import type { Choice, Trace, Working } from "./model";
import { ROUTE, STATUS, TONE } from "./labels";
import { stepDoers } from "./workflow";

export function StepList({ steps, agents = [], running }: { steps: RunSnapshot["steps"]; agents?: SubAgent[]; running: boolean }) {
  return (
    <div className="rounded-lg border bg-card p-3">
      <p className="mb-1 flex items-center gap-2 text-sm font-medium">
        {running ? <Loader2 aria-hidden className="size-4 animate-spin motion-reduce:animate-none" /> : null}
        {running
          ? agents.length
            ? "Working: a plan, several agents at the same time, then the checker…"
            : "Working: understanding the question, one query or one tool, checking the numbers…"
          : "Steps"}
      </p>
      {steps.length || agents.length ? <StepTree steps={steps} agents={agents} doers={stepDoers(steps)} /> : null}
    </div>
  );
}

/** One answer as the run sees it: live steps, then the blocks from STATE_SNAPSHOT (or the
 *  compatibility path), or the error said plainly. */
export function AnswerView({
  run,
  question,
  onChoice,
  hideSteps = false,
  omit,
}: {
  run: Pick<RunSnapshot, "steps" | "state" | "status" | "error" | "mode"> & { agents?: SubAgent[] };
  question: string;
  onChoice?: (c: Choice) => void;
  /** the live step list is drawn elsewhere (the Investigate page's run board) */
  hideSteps?: boolean;
  /** block types drawn elsewhere on the page (the Investigate page draws the plan on its board) */
  omit?: string[];
}) {
  const headingId = useId();
  if (run.status === "idle") return null;
  const working = run.state?.blocks.find((b): b is Working => b?.type === "working");
  const trace = run.state?.blocks.find((b): b is Trace => b?.type === "trace");
  const workflow = run.steps.length && run.status !== "running" ? <WorkflowPanel steps={run.steps} agents={run.agents ?? []} trace={trace} /> : undefined;
  const route = working ? ROUTE[working.route] : undefined;
  const errorLabel = run.error?.code === 429 || run.error?.code === "budget" || run.error?.code === "limited" ? "Budget" : run.error?.kind === "network" || run.error?.kind === "dropped" ? "Unavailable" : "Error";

  return (
    <section aria-live="polite" aria-busy={run.status === "running"} className="space-y-4 text-left" aria-label="Answer">
      {!hideSteps && (run.status === "running" || (run.steps.length > 0 && !run.state)) ? (
        <StepList steps={run.steps} agents={run.agents ?? []} running={run.status === "running"} />
      ) : null}

      {run.error ? (
        <div className="space-y-1 rounded-lg border border-bad/40 bg-wash-bad p-3">
          <StatusPill tone={errorLabel === "Budget" ? "warn" : "bad"}>{errorLabel}</StatusPill>
          <p className="text-sm">{run.error.message}</p>
        </div>
      ) : null}

      {run.state ? (
        <article aria-labelledby={headingId} className="space-y-5 rounded-2xl border bg-card p-5 shadow-sm sm:p-6">
          <header className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <StatusPill tone={TONE[run.state.status] ?? "neutral"}>{STATUS[run.state.status] ?? run.state.status}</StatusPill>
              {route ? <span className="text-xs text-muted-foreground">{route}</span> : null}
            </div>
            <h2 id={headingId} className="text-2xl font-bold tracking-tight text-balance first-letter:uppercase">{run.state.question || question}</h2>
          </header>
          <BlockList blocks={omit?.length ? run.state.blocks.filter((b) => !omit.includes(b?.type)) : run.state.blocks} onChoice={onChoice} workflow={workflow} />
          {trace && run.status === "done" ? <Thumbs key={trace.trace_id} subject={{ kind: "answer", id: trace.trace_id }} /> : null}
          {run.mode === "compat" ? (
            <p className="text-xs text-muted-foreground">
              Compatibility view: this service does not stream steps yet, so the answer is shown as text and rows.
            </p>
          ) : null}
        </article>
      ) : null}
    </section>
  );
}
