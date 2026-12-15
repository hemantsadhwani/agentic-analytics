// The run board's small parts: a pipeline node, a state chip, an agent's column header, a task
// card. Every state is a word and an icon; colour only repeats it.
import { Ban, BarChart3, Check, CircleDashed, CircleStop, CircleX, FileText, Loader2, Share2, ShieldCheck, TrendingUp, type LucideIcon } from "lucide-react";
import { StatusPill } from "@/components/StatusPill";
import type { Tone } from "@/blocks/labels";
import { cn } from "@/lib/utils";
import { seconds, type AgentName, type BoardNode, type Card, type CardState, type ColumnState, type NodeState } from "./board";

/** The four specialists: identity colour (one per agent, everywhere on the page), role, and the
 *  technique each one uses (backed by agentic_reporting/investigate/agents.py and the modules it
 *  calls: cuts.py, forecast_evidence.py, doc_index.py, graph_chat.py). */
export const AGENT_META: Record<
  AgentName,
  { label: string; icon: LucideIcon; role: string; tech: string; finds: string; dot: string; top: string; left: string; bar: string }
> = {
  sales: {
    label: "Sales analyst",
    icon: BarChart3,
    role: "model picks the cuts, code computes",
    tech: "governed SQL",
    finds: "Splits the change one way at a time, then looks inside the part that moved most.",
    dot: "bg-series-1",
    top: "border-t-series-1",
    left: "border-l-series-1",
    bar: "bg-series-1",
  },
  forecast: {
    label: "Forecast check",
    icon: TrendingUp,
    role: "tools only, no model",
    tech: "MCP",
    finds: "Says whether the later period fell inside the range the forecast expected.",
    dot: "bg-series-3",
    top: "border-t-series-3",
    left: "border-l-series-3",
    bar: "bg-series-3",
  },
  documents: {
    label: "Documents",
    icon: FileText,
    role: "code finds, model cites",
    tech: "hybrid search",
    finds: "Finds the promotions and data notes recorded in the two periods, with sources.",
    dot: "bg-series-2",
    top: "border-t-series-2",
    left: "border-l-series-2",
    bar: "bg-series-2",
  },
  relationships: {
    label: "Relationships",
    icon: Share2,
    role: "model writes the query, code guards",
    tech: "knowledge graph",
    finds: "Lists what belongs to the part that moved: names only, no numbers.",
    dot: "bg-series-5",
    top: "border-t-series-5",
    left: "border-l-series-5",
    bar: "bg-series-5",
  },
};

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

function Tag({ children }: { children: string }) {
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

const COL_WORD: Partial<Record<ColumnState, string>> = { queued: "In the plan", active: "Working", done: "Done", failed: "Failed", unused: "Not needed" };
const COL_TONE: Record<ColumnState, Tone> = { idle: "neutral", queued: "neutral", active: "busy", done: "good", failed: "bad", unused: "neutral" };

/** The connector into or out of an agent's column, by the column's state. */
export function stubCls(s: ColumnState): string {
  switch (s) {
    case "active":
      return "board-dash board-flow text-primary";
    case "queued":
      return "board-dash text-primary/60";
    case "done":
      return "bg-good";
    case "failed":
      return "bg-bad";
    case "unused":
      return "bg-border opacity-40";
    default:
      return "bg-border";
  }
}

export function AgentHeader({ agent, state }: { agent: AgentName; state: ColumnState }) {
  const m = AGENT_META[agent];
  const word = COL_WORD[state];
  return (
    <li className="relative lg:pt-6" data-agent-column={agent} data-state={state}>
      <span aria-hidden className={cn("absolute top-0 left-1/2 hidden h-6 w-0.5 -translate-x-1/2 lg:block", stubCls(state))} />
      <div className={cn("flex h-full flex-col gap-1.5 rounded-xl border border-t-4 bg-card p-3", m.top, state === "unused" && "bg-muted")}>
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <m.icon aria-hidden className="size-4 shrink-0" />
          <span className="text-sm font-semibold">{m.label}</span>
          {word ? (
            <StatusPill tone={COL_TONE[state]} className="ml-auto">
              {word}
            </StatusPill>
          ) : (
            <span className="sr-only">(not started)</span>
          )}
        </div>
        <div className="flex flex-wrap gap-1">
          <Tag>{m.role}</Tag>
          <span className="rounded-full border border-dashed px-1.5 text-[11px] leading-5 whitespace-nowrap text-ink2">{m.tech}</span>
        </div>
        <p className="text-xs text-ink2">{m.finds}</p>
      </div>
    </li>
  );
}

const CARD_WORD: Record<CardState, string> = { queued: "Queued", running: "Working", done: "Done", failed: "Failed", skipped: "Skipped" };
const CARD_TONE: Record<CardState, Tone> = { queued: "neutral", running: "busy", done: "good", failed: "bad", skipped: "neutral" };
const CARD_ICON: Record<CardState, LucideIcon> = { queued: CircleDashed, running: Loader2, done: Check, failed: CircleX, skipped: Ban };

function CardPill({ state }: { state: CardState }) {
  const Icon = CARD_ICON[state];
  return (
    <StatusPill tone={CARD_TONE[state]} className="ml-auto gap-1">
      <Icon aria-hidden className={cn("size-3", state === "running" && "animate-spin motion-reduce:animate-none")} />
      {CARD_WORD[state]}
    </StatusPill>
  );
}

/** What the code checker said about this task's finding, in a few words. */
function checkMark(f: NonNullable<Card["finding"]>, agent: AgentName): { good: boolean; text: string } | null {
  if (f.status === "failed") return null;
  if (f.checked === true) return { good: true, text: "Checked by code" };
  if (f.status === "unchecked" || f.checked === false) return { good: false, text: "Could not be checked" };
  if (f.status === "nothing") return { good: false, text: "Nothing found" };
  if (agent === "relationships") return { good: false, text: "Names only: no numbers to check" };
  return null;
}

/** Scroll to the finding this task wrote in the answer below, and focus it. */
export function showFinding(taskId: string) {
  if (!/^[\w-]+$/.test(taskId)) return;
  const el = document.querySelector<HTMLElement>(`[data-finding="${taskId}"]`);
  if (!el) return;
  const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  el.scrollIntoView({ behavior: still ? "auto" : "smooth", block: "start" });
  el.focus({ preventScroll: true });
}

export function TaskCard({ card }: { card: Card }) {
  const m = AGENT_META[card.agent];
  const mark = card.finding ? checkMark(card.finding, card.agent) : null;
  const body = (
    <>
      <span className="flex items-center gap-2">
        <span className="inline-flex items-center gap-1 text-[11px] font-semibold lg:hidden">
          <span aria-hidden className={cn("size-2 rounded-full", m.dot)} />
          {m.label}
        </span>
        <span className="text-[11px] text-muted-foreground tabular-nums">{card.id}</span>
        <CardPill state={card.state} />
      </span>
      <span className="block text-sm">{card.ask}</span>
      {card.state === "running" && card.step ? <span className="block truncate text-xs text-muted-foreground">{card.step}</span> : null}
      {card.ms !== null && (card.state === "done" || card.state === "failed") ? (
        <span className="block text-xs text-muted-foreground tabular-nums">{seconds(card.ms)}</span>
      ) : null}
      {card.playbook ? <span className="block text-[11px] text-muted-foreground">Added by the playbook rule</span> : null}
      {card.state === "failed" && card.note ? <span className="block text-xs text-muted-foreground">{card.note}</span> : null}
      {card.finding ? (
        <span className="block border-t pt-1.5">
          <span className="block truncate text-xs font-medium">{card.finding.title}</span>
          {card.finding.more > 0 ? <span className="block text-[11px] text-muted-foreground">and {card.finding.more} more</span> : null}
          {mark ? (
            <span className={cn("mt-0.5 inline-flex items-center gap-1 text-[11px]", mark.good ? "font-medium text-good" : "text-muted-foreground")}>
              {mark.good ? <ShieldCheck aria-hidden className="board-pop size-3.5" /> : null}
              {mark.text}
            </span>
          ) : null}
        </span>
      ) : null}
    </>
  );
  const cls = cn(
    "board-in block w-full min-w-0 space-y-1 rounded-lg border border-l-4 bg-card p-2.5 text-left",
    m.left,
    card.state === "running" && "ring-2 ring-primary/30",
    (card.state === "queued" || card.state === "skipped") && "border-dashed",
  );
  return (
    <li data-task-card={card.id} data-state={card.state}>
      {card.state === "done" && card.finding ? (
        <button type="button" className={cn(cls, "cursor-pointer hover:border-ring focus-visible:ring-2 focus-visible:ring-ring")} onClick={() => showFinding(card.id)}>
          {body}
          <span className="sr-only">Show this finding in the answer</span>
        </button>
      ) : (
        <div className={cls}>{body}</div>
      )}
    </li>
  );
}
