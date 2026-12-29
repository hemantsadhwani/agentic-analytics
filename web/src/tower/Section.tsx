// One step of a case on the page: what it is, who does it, how far it is, and what came out.
import { useId, type ReactNode } from "react";
import { formatNumber } from "@agentic/console-kit/format";
import { NodePill, type NodeState } from "@agentic/console-kit/run-node";
import { cn } from "@agentic/console-kit/cn";
import type { BoardRow } from "@/api/tower";
import { useClock } from "./useTower";
import { Who, type Doer } from "./Who";

/** After this long a running time says nothing useful, so it is not shown. */
const LONGEST_SECONDS = 600;

/** How long a step took, or how long it has worked so far. */
export function Seconds({ row }: { row: BoardRow | null }) {
  const running = row?.state === "running" && !!row.started_at;
  const now = useClock(running);
  if (!row) return null;
  if (typeof row.seconds === "number") return <span className="text-sm text-ink2 tabular-nums">{formatNumber(row.seconds)} s</span>;
  if (!running || !row.started_at) return null;
  const soFar = Math.max(0, Math.floor((now - Date.parse(row.started_at)) / 1000));
  return soFar <= LONGEST_SECONDS ? <span className="text-sm text-ink2 tabular-nums">{soFar} s</span> : null;
}

type Props = { title: string; who: Doer[]; state: NodeState; row?: BoardRow | null; /** a better word for the state than the usual one */ pill?: ReactNode; id?: string; className?: string; children?: ReactNode };

/** A step with its heading. A step that has not started yet stays quiet: one line, no box around it. */
export function Section({ title, who, state, row = null, pill, id, className, children }: Props) {
  const heading = useId();
  const quiet = state === "idle" || state === "unused";
  return (
    <section id={id} aria-labelledby={heading} data-state={state} className={cn("rounded-xl border p-4 sm:p-5", quiet ? "border-dashed" : "bg-card", state === "active" && "border-primary ring-2 ring-primary/30", className)}>
      <header className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <h3 id={heading} className={cn("text-lg font-semibold", quiet && "text-ink2")}>{title}</h3>
        {who.map((one) => <Who key={one} who={one} />)}
        <span className="ml-auto flex items-center gap-2">
          <Seconds row={row} />
          {pill ?? <NodePill state={state} className="text-[13px]" />}
          {state === "idle" ? <span aria-hidden className="text-sm text-muted-foreground">Not started</span> : null}
        </span>
      </header>
      {state === "failed" && row?.found ? <p className="mt-3 text-bad">{row.found}</p> : null}
      {children ? <div className="mt-4 space-y-4">{children}</div> : null}
    </section>
  );
}
