// The cases of a run as a row of cards. They come in one by one; pressing one opens it below.
import { Loader2 } from "lucide-react";
import { StatusPill } from "@agentic/console-kit/status-pill";
import { cn } from "@agentic/console-kit/cn";
import type { CaseSummary } from "@/api/tower";
import { atRest } from "./useTower";
import { statusOf } from "./words";

/** Where a case is, in a pill; a case at work also has a moving mark. */
export function CaseStatus({ one }: { one: CaseSummary }) {
  const { text, tone } = statusOf(one);
  return (
    <StatusPill tone={tone} className="gap-1 text-[13px] tracking-normal">
      {atRest(one) ? null : <Loader2 aria-hidden className="size-3 animate-spin motion-reduce:animate-none" />}
      {text}
    </StatusPill>
  );
}

function CaseCard({ one, open, onOpen }: { one: CaseSummary; open: boolean; onOpen: () => void }) {
  return (
    <button
      type="button"
      aria-pressed={open}
      onClick={onOpen}
      className={cn("flex h-full w-full cursor-pointer flex-col items-start justify-between gap-2 rounded-xl border-2 bg-card p-3 text-left hover:border-primary", open && "border-primary bg-wash-info")}
    >
      <span className="leading-snug font-semibold">{one.title}</span>
      <span className="flex flex-wrap gap-1">
        <CaseStatus one={one} />
        {one.replay_run ? <StatusPill tone="neutral" className="text-[13px] tracking-normal">Replay</StatusPill> : null}
      </span>
    </button>
  );
}

/** The cards. `openId` is the case that is open below them. */
export function CaseCards({ cases, openId, onOpen }: { cases: CaseSummary[]; openId: string; onOpen: (id: string) => void }) {
  return (
    <ul aria-label="Cases" className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
      {cases.map((one) => (
        <li key={one.id} className="board-in">
          <CaseCard one={one} open={one.id === openId} onOpen={() => onOpen(one.id)} />
        </li>
      ))}
    </ul>
  );
}
