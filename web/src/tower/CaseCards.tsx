// The cases of a run as one low row of cards. They come in one by one; pressing one opens it below.
import { Loader2 } from "lucide-react";
import { StatusPill } from "@agentic/console-kit/status-pill";
import { cn } from "@agentic/console-kit/cn";
import type { Case, CaseSummary } from "@/api/tower";
import { atRest } from "./useTower";
import { monthName, statusOf } from "@/words";

/** A line of the list. The list does not say whether a person has decided; only the open case knows. */
type Line = CaseSummary & { decision?: Case["decision"] };

/** Where a case is, in a pill; a case at work also has a moving mark. */
export function CaseStatus({ one, className }: { one: Line; className?: string }) {
  const { text, tone } = statusOf(one);
  return (
    <StatusPill tone={tone} className={cn("gap-1 text-[13px] tracking-normal", className)}>
      {atRest(one) ? null : <Loader2 aria-hidden className="size-3 animate-spin motion-reduce:animate-none" />}
      {text}
    </StatusPill>
  );
}

/** The title. The month is only read out when the heading above the cards already shows it. */
function Title({ one, sameMonth }: { one: CaseSummary; sameMonth: boolean }) {
  const month = ` in ${monthName(one.month)}`;
  if (!sameMonth || !one.title.endsWith(month)) return one.title;
  return <>{one.title.slice(0, -month.length)}<span className="sr-only">{month}</span></>;
}

function CaseCard({ one, open, sameMonth, onOpen }: { one: Line; open: boolean; sameMonth: boolean; onOpen: () => void }) {
  return (
    <button
      type="button"
      aria-pressed={open}
      onClick={onOpen}
      className={cn("flex h-full w-full cursor-pointer flex-col items-start justify-between gap-1 rounded-xl border-2 bg-card px-3 py-1.5 text-left hover:border-primary", open && "border-primary bg-wash-info")}
    >
      <span className="text-[15px] leading-tight font-semibold"><Title one={one} sameMonth={sameMonth} /></span>
      <span className="flex flex-wrap gap-1">
        <CaseStatus one={one} className="px-1.5" />
        {one.replay_run ? <StatusPill tone="neutral" className="px-1.5 text-[13px] tracking-normal">Replay</StatusPill> : null}
      </span>
    </button>
  );
}

type Props = { cases: Line[]; /** the case that is open below */ openId: string; /** all are of the month in the heading */ sameMonth: boolean; onOpen: (id: string) => void };

/** The cards, one for each case. */
export function CaseCards({ cases, openId, sameMonth, onOpen }: Props) {
  return (
    <ul aria-label="Cases" className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
      {cases.map((one) => (
        <li key={one.id} className="board-in">
          <CaseCard one={one} open={one.id === openId} sameMonth={sameMonth} onOpen={() => onOpen(one.id)} />
        </li>
      ))}
    </ul>
  );
}
