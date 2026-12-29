// Up to four agents look at one case at the same time; code checks their numbers; then the finding is shown.
import { BarChart3, Bot, FileText, Share2, ShieldCheck, TrendingUp, type LucideIcon } from "lucide-react";
import { NodePill, type NodeState } from "@agentic/console-kit/run-node";
import { cn } from "@agentic/console-kit/cn";
import type { Board, BoardRow, Case, Finding } from "@/api/tower";
import { Thumbs } from "@/oversight/Thumbs";
import { Seconds, Section } from "./Section";
import { checkState, currentStep, laneOf, specialists, stageOf } from "./stages";
import { Who } from "./Who";

/** What each specialist looks at, shown until it has found something. */
const LOOKS_AT: Record<string, { icon: LucideIcon; task: string }> = {
  sales: { icon: BarChart3, task: "Which part of sales moved most?" },
  forecast: { icon: TrendingUp, task: "Was the month outside its forecast range?" },
  documents: { icon: FileText, task: "Is there a note or a promotion for this month?" },
  relationships: { icon: Share2, task: "What belongs to the part that moved?" },
};

const LANE: Record<NodeState, string> = {
  idle: "border-dashed",
  active: "border-primary bg-wash-info",
  done: "border-good/60",
  failed: "border-bad/60 bg-wash-bad",
  stopped: "border-warning/60",
  unused: "border-dashed bg-muted",
};

function Lane({ row, state }: { row: BoardRow; state: NodeState }) {
  const { icon: Icon, task } = LOOKS_AT[row.specialist ?? ""] ?? { icon: Bot, task: "" };
  return (
    <li data-specialist={row.specialist} data-state={state} className={cn("flex min-h-32 flex-col gap-1.5 rounded-lg border-2 px-3 py-2", LANE[state])}>
      <p className="flex items-center gap-2 font-semibold">
        <Icon aria-hidden className="size-5 shrink-0 text-primary" />
        {row.label}
      </p>
      <p className={cn("flex-1", row.found ? "text-foreground" : "text-ink2")}>{row.found || task}</p>
      <p className="flex items-center justify-between gap-2">
        <NodePill state={state} className="text-[13px]" />
        {state === "idle" ? <span aria-hidden className="text-sm text-muted-foreground">Not asked yet</span> : null}
        <Seconds row={row} />
      </p>
    </li>
  );
}

const CHECK_WORDS: Partial<Record<NodeState, string>> = {
  idle: "Starts when the agents have reported.",
  active: "Checking the agents' numbers. Then the writer writes the finding.",
  done: "Every number in the finding was checked.",
  unused: "There is no finding to check.",
};

function CodeCheck({ state }: { state: NodeState }) {
  return (
    <p data-testid="code-check" data-state={state} className={cn("flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border-2 px-3 py-1.5", LANE[state])}>
      <ShieldCheck aria-hidden className="size-5 text-primary" />
      <span className="font-semibold">Check</span>
      <Who who="code" />
      <span className="text-ink2">{CHECK_WORDS[state]}</span>
      <NodePill state={state} className="ml-auto text-[13px]" />
    </p>
  );
}

function Found({ finding }: { finding: Finding }) {
  return (
    <div role="group" aria-label="The finding" className="rounded-lg bg-wash-info px-4 py-2.5">
      <p className="text-sm font-semibold text-accent-foreground">What they found</p>
      <p className="mt-1 text-lg leading-relaxed">{finding.sentences.join(" ")}</p>
    </div>
  );
}

/** One line of what came out. The whole finding stays readable while the next step works. */
function resultOf(one: Case, found: string | undefined): string {
  const sentences = one.finding?.sentences ?? [];
  if (one.status === "review") return sentences.join(" ");
  return found || (sentences.at(-1) ?? "");
}

/** The investigation, as it happens. A closed case that never came to it has none. */
export function Investigation({ one, board }: { one: Case; board: Board | null }) {
  const stage = stageOf(one, board, "investigate");
  const lanes = specialists(board);
  if (stage.state === "unused") return null;
  const over = stage.state !== "active" && stage.state !== "idle";
  const thumbs = one.finding && one.closed_as ? <Thumbs key={one.id} subject={{ kind: "case", id: one.id }} /> : null;
  return (
    <Section title="Agents investigate" who={["agents"]} {...stage} current={currentStep(one, board) === "investigate"} result={resultOf(one, stage.row?.found)} foot={thumbs}>
      {lanes.length ? (
        <>
          <ul aria-label="The specialist agents" className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {lanes.map((row) => <Lane key={row.specialist} row={row} state={laneOf(row, over)} />)}
          </ul>
          <CodeCheck state={checkState(one, board)} />
        </>
      ) : null}
      {one.finding ? <Found finding={one.finding} /> : null}
    </Section>
  );
}
