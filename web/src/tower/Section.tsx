// The frame of one step: what it is, who does it, how far it is. The step at work is open. A finished step
// folds to one line with what came out, and a viewer can open it again.
import { useId, useState, type ReactNode } from "react";
import { formatNumber } from "@agentic/console-kit/format";
import { Button } from "@agentic/console-kit/button";
import { NodePill, type NodeState } from "@agentic/console-kit/run-node";
import { cn } from "@agentic/console-kit/cn";
import type { BoardRow } from "@/api/tower";
import { noteHand } from "./follow";
import { useClock } from "./useTower";
import { Who, type Doer } from "./Who";

/** After this long a running time says nothing useful, so it is not shown. */
const LONGEST_SECONDS = 600;

/** How long a step took, or how long it has worked so far. */
export function Seconds({ row }: { row: BoardRow | null }) {
  const running = row?.state === "running" && !!row.started_at;
  const now = useClock(running);
  if (!row) return null;
  if (typeof row.seconds === "number") return <span className="text-sm whitespace-nowrap text-ink2 tabular-nums">{formatNumber(row.seconds)} s</span>;
  if (!running || !row.started_at) return null;
  const soFar = Math.max(0, Math.floor((now - Date.parse(row.started_at)) / 1000));
  return soFar <= LONGEST_SECONDS ? <span className="text-sm whitespace-nowrap text-ink2 tabular-nums">{soFar} s</span> : null;
}

type Props = {
  title: string;
  who: Doer[];
  state: NodeState;
  row?: BoardRow | null;
  /** the step at work, or the one that tells how the case ended: open, and kept on screen */
  current: boolean;
  /** what came out, in one line, for the folded step */
  result?: string;
  /** a better word for the state than the usual one */
  pill?: ReactNode;
  id?: string;
  /** stays under the step, open or folded */
  foot?: ReactNode;
  children?: ReactNode;
};

const FRAME: Partial<Record<NodeState, string>> = { idle: "border-dashed", unused: "border-dashed", active: "bg-card border-primary ring-2 ring-primary/30" };

/** One step of the case. */
export function Section({ title, who, state, row = null, current, result, pill, id, foot, children }: Props) {
  const heading = useId();
  const content = useId();
  const [chosen, setChosen] = useState<boolean | null>(null); // null: nobody has folded or unfolded it by hand
  const open = !!children && (chosen ?? current);
  const toggle = () => {
    noteHand();
    setChosen(!open);
  };
  return (
    <section id={id} aria-labelledby={heading} data-state={state} data-current={current} className={cn("scroll-mt-2 rounded-xl border px-4 py-2.5", FRAME[state] ?? "bg-card")}>
      <header className="flex min-h-8 flex-wrap items-center gap-x-3 gap-y-1 md:flex-nowrap">
        <h3 id={heading} className={cn("text-lg font-semibold whitespace-nowrap", state === "idle" && "text-ink2")}>{title}</h3>
        {who.map((one) => <Who key={one} who={one} />)}
        <p className="min-w-0 flex-1 basis-full md:basis-0">{open ? null : result}</p>
        <Seconds row={row} />
        {pill ?? <NodePill state={state} className="text-[13px]" />}
        {state === "idle" ? <span aria-hidden className="text-sm whitespace-nowrap text-muted-foreground">Not started</span> : null}
        {children && !current && state !== "idle" ? (
          <Button type="button" variant="link" size="sm" className="px-1" aria-expanded={open} aria-controls={content} aria-label={`${open ? "Hide" : "Show"}: ${title}`} onClick={toggle}>
            {open ? "Hide" : "Show"}
          </Button>
        ) : null}
      </header>
      {state === "failed" && row?.found ? <p className="mt-1 text-bad">{row.found}</p> : null}
      <div id={content} hidden={!open} className="mt-2.5 space-y-2.5">{open ? children : null}</div>
      {foot ? <div className="mt-1.5">{foot}</div> : null}
    </section>
  );
}
