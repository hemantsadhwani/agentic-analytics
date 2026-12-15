import { useId } from "react";
import { Check, CircleX, Loader2 } from "lucide-react";
import type { RunSnapshot, Step, SubAgent } from "@/agui/run";
import { StatusPill } from "@/components/StatusPill";
import { BlockList } from "./BlockList";
import type { Choice, Working } from "./model";
import { ROUTE, STATUS, TONE, stepLabel } from "./labels";

function StepItem({ s }: { s: Step }) {
  return (
    <li className="flex items-center gap-2">
      {s.status === "done" ? (
        <Check aria-hidden className="size-4 text-good" />
      ) : (
        <Loader2 aria-hidden className="size-4 animate-spin text-muted-foreground motion-reduce:animate-none" />
      )}
      <span className={s.status === "done" ? "" : "text-muted-foreground"}>{stepLabel(s.name)}</span>
      <span className="sr-only">{s.status === "done" ? "(done)" : "(running)"}</span>
    </li>
  );
}

const AGENT_WORD = { running: "running", done: "done", failed: "failed" } as const;
const SHOWN = 4; // a task's last steps; the earlier ones are counted

/** One task's own steps, under its agent's name and status (a word, not colour alone). */
function AgentGroup({ agent, steps }: { agent: SubAgent; steps: Step[] }) {
  const hidden = Math.max(0, steps.length - SHOWN);
  return (
    <div className="min-w-0 rounded-md border bg-background/60 px-2.5 py-1.5" data-agent={agent.id}>
      <p className="flex items-center gap-2 text-sm font-medium">
        {agent.status === "running" ? (
          <Loader2 aria-hidden className="size-4 animate-spin text-primary motion-reduce:animate-none" />
        ) : agent.status === "failed" ? (
          <CircleX aria-hidden className="size-4 text-bad" />
        ) : (
          <Check aria-hidden className="size-4 text-good" />
        )}
        <span>{agent.label}</span>
        <span className="text-xs font-normal text-muted-foreground">({AGENT_WORD[agent.status]})</span>
      </p>
      {agent.status === "failed" && agent.message ? <p className="text-xs text-muted-foreground">{agent.message}</p> : null}
      {steps.length ? (
        <ol className="mt-0.5 space-y-0.5 pl-1 text-sm" aria-label={`Steps of ${agent.label}`}>
          {hidden ? <li className="text-xs text-muted-foreground">{hidden} earlier {hidden === 1 ? "step" : "steps"} done</li> : null}
          {steps.slice(-SHOWN).map((s) => (
            <StepItem key={s.id} s={s} />
          ))}
        </ol>
      ) : null}
    </div>
  );
}

/** The run's own steps in order; an investigation's tasks sit where they started, grouped with
 *  their own steps. Tasks that started together share one row: several agents at once. */
function StepTree({ steps, agents }: { steps: Step[]; agents: SubAgent[] }) {
  const own = steps.filter((s) => !s.agent);
  const known = new Set(agents.map((a) => a.id));
  const items: React.ReactNode[] = [];
  const byAt = new Map<number, SubAgent[]>();
  for (const a of agents) byAt.set(a.at, [...(byAt.get(a.at) ?? []), a]);
  // own steps before position `at` (counted over all steps) come first
  let ownShown = 0;
  const ownBefore = (at: number) => own.filter((s) => steps.indexOf(s) < at).length;
  const flush = (upTo: number) => {
    for (; ownShown < upTo; ownShown++) items.push(<StepItem key={own[ownShown]!.id} s={own[ownShown]!} />);
  };
  for (const at of [...byAt.keys()].sort((x, y) => x - y)) {
    flush(ownBefore(at));
    const group = byAt.get(at)!;
    items.push(
      <li key={`g${at}`} className="py-1">
        {group.length > 1 ? <p className="mb-1 text-xs text-muted-foreground">At the same time:</p> : null}
        <div className="grid gap-1.5 sm:grid-cols-2">
          {group.map((a) => (
            <AgentGroup key={a.id} agent={a} steps={steps.filter((s) => s.agent === a.id)} />
          ))}
        </div>
      </li>,
    );
  }
  flush(own.length);
  // a step tagged with a run this page never saw start (an older stream): listed as is
  steps.filter((s) => s.agent && !known.has(s.agent)).forEach((s) => items.push(<StepItem key={s.id} s={s} />));
  return (
    <ol className="space-y-0.5 text-sm" aria-label="Steps">
      {items}
    </ol>
  );
}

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
      {steps.length || agents.length ? <StepTree steps={steps} agents={agents} /> : null}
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
          <BlockList blocks={omit?.length ? run.state.blocks.filter((b) => !omit.includes(b?.type)) : run.state.blocks} onChoice={onChoice} />
          {run.mode === "compat" ? (
            <p className="text-xs text-muted-foreground">
              Compatibility view: this service does not stream steps yet, so the answer is shown as text and rows.
            </p>
          ) : null}
          {run.steps.length && run.status !== "running" ? (
            <details className="text-xs text-muted-foreground">
              <summary className="cursor-pointer">Steps it ran</summary>
              {run.agents?.length ? (
                <div className="mt-1">
                  <StepTree steps={run.steps} agents={run.agents} />
                </div>
              ) : (
                <ol className="mt-1 list-decimal pl-5">
                  {run.steps.map((s) => (
                    <li key={s.id}>{stepLabel(s.name)}</li>
                  ))}
                </ol>
              )}
            </details>
          ) : null}
        </article>
      ) : null}
    </section>
  );
}
