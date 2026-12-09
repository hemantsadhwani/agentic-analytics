import { useId } from "react";
import { Check, Loader2 } from "lucide-react";
import type { RunSnapshot } from "@/agui/run";
import { StatusPill } from "@/components/StatusPill";
import { BlockList } from "./BlockList";
import type { Choice, Working } from "./model";
import { ROUTE, STATUS, TONE, stepLabel } from "./labels";

export function StepList({ steps, running }: { steps: RunSnapshot["steps"]; running: boolean }) {
  return (
    <div className="rounded-lg border bg-card p-3">
      <p className="mb-1 flex items-center gap-2 text-sm font-medium">
        {running ? <Loader2 aria-hidden className="size-4 animate-spin motion-reduce:animate-none" /> : null}
        {running ? "Working: understanding the question, one query or one tool, checking the numbers…" : "Steps"}
      </p>
      {steps.length ? (
        <ol className="space-y-0.5 text-sm" aria-label="Steps">
          {steps.map((s) => (
            <li key={s.id} className="flex items-center gap-2">
              {s.status === "done" ? (
                <Check aria-hidden className="size-4 text-good" />
              ) : (
                <Loader2 aria-hidden className="size-4 animate-spin text-muted-foreground motion-reduce:animate-none" />
              )}
              <span className={s.status === "done" ? "" : "text-muted-foreground"}>{stepLabel(s.name)}</span>
              <span className="sr-only">{s.status === "done" ? "(done)" : "(running)"}</span>
            </li>
          ))}
        </ol>
      ) : null}
    </div>
  );
}

/** One answer as the run sees it: live steps, then the blocks from STATE_SNAPSHOT (or the
 *  compatibility path), or the error said plainly. */
export function AnswerView({
  run,
  question,
  onChoice,
}: {
  run: Pick<RunSnapshot, "steps" | "state" | "status" | "error" | "mode">;
  question: string;
  onChoice?: (c: Choice) => void;
}) {
  const headingId = useId();
  if (run.status === "idle") return null;
  const working = run.state?.blocks.find((b): b is Working => b?.type === "working");
  const route = working ? ROUTE[working.route] : undefined;
  const errorLabel = run.error?.code === 429 || run.error?.code === "budget" || run.error?.code === "limited" ? "Budget" : run.error?.kind === "network" || run.error?.kind === "dropped" ? "Unavailable" : "Error";

  return (
    <section aria-live="polite" aria-busy={run.status === "running"} className="space-y-4 text-left" aria-label="Answer">
      {run.status === "running" || (run.steps.length > 0 && !run.state) ? (
        <StepList steps={run.steps} running={run.status === "running"} />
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
          <BlockList blocks={run.state.blocks} onChoice={onChoice} />
          {run.mode === "compat" ? (
            <p className="text-xs text-muted-foreground">
              Compatibility view: this service does not stream steps yet, so the answer is shown as text and rows.
            </p>
          ) : null}
          {run.steps.length && run.status !== "running" ? (
            <details className="text-xs text-muted-foreground">
              <summary className="cursor-pointer">Steps it ran</summary>
              <ol className="mt-1 list-decimal pl-5">
                {run.steps.map((s) => (
                  <li key={s.id}>{stepLabel(s.name)}</li>
                ))}
              </ol>
            </details>
          ) : null}
        </article>
      ) : null}
    </section>
  );
}
