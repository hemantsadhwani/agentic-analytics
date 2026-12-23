import { Check, CircleX, Loader2 } from "lucide-react";
import type { Step, SubAgent } from "@/agui/run";
import { cn } from "@agentic/console-kit/cn";
import { stepLabel } from "../labels";

type Doers = Map<number, string>;

const QUIET = "text-muted-foreground";
const TAG: Record<string, string> = { Code: QUIET, Guardrail: QUIET, "Search tool": QUIET, "Forecast tool": QUIET };
const MODEL_TAG = "border-primary/40 text-primary"; // any other doer is a model, by name

/** A step's doer is shown as a small tag beside it ("Code", "Gemma 3 12B"). */
function StepItem({ s, doers }: { s: Step; doers: Doers }) {
  const doer = doers.get(s.id);
  return (
    <li className="flex items-center gap-2">
      {s.status === "done" ? (
        <Check aria-hidden className="size-4 text-good" />
      ) : (
        <Loader2 aria-hidden className="size-4 animate-spin text-muted-foreground motion-reduce:animate-none" />
      )}
      <span className={s.status === "done" ? "" : "text-muted-foreground"}>{stepLabel(s.name)}</span>
      {doer ? <span className={cn("rounded border px-1 text-[10px] leading-4 whitespace-nowrap", TAG[doer] ?? MODEL_TAG)}>{doer}</span> : null}
      <span className="sr-only">{s.status === "done" ? "(done)" : "(running)"}</span>
    </li>
  );
}

const AGENT_WORD = { running: "running", done: "done", failed: "failed" } as const;
const SHOWN = 4; // a task's last steps; the earlier ones are counted

/** One task's own steps, under its agent's name and status (a word, not colour alone). */
function AgentGroup({ agent, steps, doers }: { agent: SubAgent; steps: Step[]; doers: Doers }) {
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
            <StepItem key={s.id} s={s} doers={doers} />
          ))}
        </ol>
      ) : null}
    </div>
  );
}

/** The run's own steps in order; an investigation's tasks sit where they started, grouped with
 *  their own steps. Tasks that started together share one row: several agents at once. */
export function StepTree({ steps, agents, doers }: { steps: Step[]; agents: SubAgent[]; doers: Doers }) {
  const own = steps.filter((s) => !s.agent);
  const known = new Set(agents.map((a) => a.id));
  const items: React.ReactNode[] = [];
  const byAt = new Map<number, SubAgent[]>();
  for (const a of agents) byAt.set(a.at, [...(byAt.get(a.at) ?? []), a]);
  // own steps before position `at` (counted over all steps) come first
  let ownShown = 0;
  const ownBefore = (at: number) => own.filter((s) => steps.indexOf(s) < at).length;
  const flush = (upTo: number) => {
    for (; ownShown < upTo; ownShown++) items.push(<StepItem key={own[ownShown]!.id} s={own[ownShown]!} doers={doers} />);
  };
  for (const at of [...byAt.keys()].sort((x, y) => x - y)) {
    flush(ownBefore(at));
    const group = byAt.get(at)!;
    items.push(
      <li key={`g${at}`} className="py-1">
        {group.length > 1 ? <p className="mb-1 text-xs text-muted-foreground">At the same time:</p> : null}
        <div className="grid gap-1.5 sm:grid-cols-2">
          {group.map((a) => (
            <AgentGroup key={a.id} agent={a} steps={steps.filter((s) => s.agent === a.id)} doers={doers} />
          ))}
        </div>
      </li>,
    );
  }
  flush(own.length);
  // a step tagged with a run this page never saw start (an older stream): listed as is
  steps.filter((s) => s.agent && !known.has(s.agent)).forEach((s) => items.push(<StepItem key={s.id} s={s} doers={doers} />));
  return (
    <ol className="space-y-0.5 text-sm" aria-label="Steps">
      {items}
    </ol>
  );
}
