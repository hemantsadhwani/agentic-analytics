// The steps of a run: a state chip, a "who does it" tag, and one node of the rail. Every state is a
// word and an icon; colour only repeats it.
import { Ban, Check, CircleDashed, CircleStop, CircleX, Loader2, type LucideIcon } from "lucide-react";
import { cn } from "./cn";
import { StatusPill, type Tone } from "./status-pill";

export type NodeState = "idle" | "active" | "done" | "failed" | "stopped" | "unused";
export type BoardNode = { state: NodeState; text: string };

const NODE_CLS: Record<NodeState, string> = {
  idle: "border-border bg-card",
  active: "border-primary bg-wash-info ring-2 ring-primary/30",
  done: "border-good/50 bg-card",
  failed: "border-bad/50 bg-wash-bad",
  stopped: "border-warning/50 bg-wash-warn",
  unused: "border-dashed bg-muted",
};
const NODE_WORD: Record<NodeState, string> = {
  idle: "Not started",
  active: "Working",
  done: "Done",
  failed: "Failed",
  stopped: "Stopped",
  unused: "Not needed",
};
const NODE_TONE: Record<NodeState, Tone> = { idle: "neutral", active: "busy", done: "good", failed: "bad", stopped: "warn", unused: "neutral" };
const NODE_ICON: Record<NodeState, LucideIcon> = { idle: CircleDashed, active: Loader2, done: Check, failed: CircleX, stopped: CircleStop, unused: Ban };

/** A state word with its icon (never colour alone). Idle says so to screen readers only. */
export function NodePill({ state, className }: { state: NodeState; className?: string }) {
  if (state === "idle") return <span className="sr-only">(not started)</span>;
  const Icon = NODE_ICON[state];
  return (
    <StatusPill tone={NODE_TONE[state]} className={cn("gap-1", className)}>
      <Icon aria-hidden className={cn("size-3", state === "active" && "animate-spin motion-reduce:animate-none")} />
      {NODE_WORD[state]}
    </StatusPill>
  );
}

/** Who does the step: "code" is grey, a model is in the accent colour. */
export function Tag({ children }: { children: string }) {
  const code = children === "code" || children.startsWith("code ");
  return (
    <span className={cn("rounded-full border px-1.5 text-[11px] leading-5 font-medium whitespace-nowrap", code ? "bg-muted text-ink2" : "border-primary/30 bg-accent text-accent-foreground")}>
      {children}
    </span>
  );
}

/** The line into a node: solid green once it is done, the accent while it works, else quiet. */
const lineCls = (s: NodeState) => (s === "done" ? "bg-good" : s === "active" ? "bg-primary" : s === "stopped" ? "bg-warning" : "bg-border");

/** One node of a rail. `first`: no line in from the left (or from above, on a phone). */
export function RailNode({ icon: Icon, name, tag, node, first }: { icon: LucideIcon; name: string; tag: string; node: BoardNode; first?: boolean }) {
  return (
    <li className="relative" data-node={name} data-state={node.state}>
      {!first ? (
        <>
          <span aria-hidden className={cn("absolute top-1/2 -left-6 hidden h-0.5 w-6 sm:block", lineCls(node.state))} />
          <span aria-hidden className={cn("absolute -top-3 left-6 h-3 w-0.5 sm:hidden", lineCls(node.state))} />
        </>
      ) : null}
      <div className={cn("flex h-full flex-col gap-1 rounded-xl border p-3 transition-colors motion-reduce:transition-none", NODE_CLS[node.state])}>
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <Icon aria-hidden className="size-4 shrink-0 text-primary" />
          <span className="text-sm font-semibold">{name}</span>
          <Tag>{tag}</Tag>
          <NodePill state={node.state} className="ml-auto" />
        </div>
        <p className="text-xs text-ink2">{node.text}</p>
      </div>
    </li>
  );
}
