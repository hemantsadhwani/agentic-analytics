// One case, step by step, as it happens: on the control room in place, and on its own page.
import { useRef, type ReactNode } from "react";
import type { UseQueryResult } from "@tanstack/react-query";
import { formatNumber } from "@agentic/console-kit/format";
import { StatusPill } from "@agentic/console-kit/status-pill";
import type { Said } from "@/api/long";
import type { Board, Case } from "@/api/tower";
import { Loaded } from "@/components/Loaded";
import { factName } from "@/words";
import { useFollow } from "./follow";
import { HandOff } from "./HandOff";
import { HowItRan } from "./HowItRan";
import { Investigation } from "./Investigation";
import { nowSentence } from "./now";
import { Proposal } from "./Proposal";
import { TicketStep } from "./TicketStep";
import { atRest } from "./useTower";
import { Who } from "./Who";

/** The word that every replay case carries, wherever it is shown. */
export const ReplayMark = () => <StatusPill tone="info" className="text-[13px]">Replay of sample data</StatusPill>;

type Fact = NonNullable<Case["facts"]>[number];
const UNIT: Record<Fact["unit"], (value: Fact["value"]) => string> = {
  units: (value) => `${formatNumber(value)} units`,
  usd: (value) => `$${formatNumber(value)}`,
  percent: (value) => `${formatNumber(value)}%`,
  text: String,
};

function WatcherSaw({ facts, replay }: { facts: Fact[]; replay: boolean }) {
  return (
    <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
      <span className="flex items-center gap-2 font-semibold">The watcher saw <Who who="code" /></span>
      <dl className="flex flex-wrap gap-x-6 gap-y-1">
        {facts.map((fact) => (
          <div key={fact.name} className="flex gap-2">
            <dt className="text-ink2">{factName(fact.name)}</dt>
            <dd className="font-semibold tabular-nums">{UNIT[fact.unit](fact.value)}</dd>
          </div>
        ))}
      </dl>
      {replay ? <ReplayMark /> : null}
    </div>
  );
}

function Now({ one, board, inPlace }: { one: Case; board: Board | null; inPlace: boolean }) {
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border-l-4 border-primary bg-wash-info px-4 py-1.5">
      <p role="status" className="text-lg font-medium">{nowSentence(one, board)}</p>
      {one.status === "wait_for_person" && !one.decision && !inPlace ? <a href="#decision" className="font-medium text-primary underline">Go to the decision</a> : null}
    </div>
  );
}

type StepsProps = { one: Case; board: Board | null; /** a look failed, so this is an older state */ lost: boolean; /** why there is no board */ noBoard: string | null; inPlace: boolean; next?: ReactNode };

function Steps({ one, board, lost, noBoard, inPlace, next }: StepsProps) {
  const root = useRef<HTMLDivElement>(null);
  useFollow(root, inPlace);
  return (
    <div ref={root} data-stop className="space-y-1.5">
      {inPlace ? <h2 className="text-xl font-bold tracking-tight text-balance">{one.title}</h2> : null}
      <Now one={one} board={board} inPlace={inPlace} />
      {lost ? <p role="alert" className="text-sm">The connection dropped. This is the last state seen; the page keeps trying.</p> : null}
      {noBoard ? <p role="alert" className="text-sm">The live board is not here: {noBoard}</p> : null}
      <WatcherSaw facts={one.facts ?? []} replay={!!one.replay_run} />
      <Investigation one={one} board={board} />
      <HandOff one={one} board={board} />
      <Proposal one={one} board={board} />
      <TicketStep one={one} board={board} />
      {next}
      {one.closed_as || (atRest(one) && !inPlace) ? <HowItRan one={one} board={board} /> : null}
    </div>
  );
}

type Props = { caseQuery: UseQueryResult<Said<Case>>; boardQuery: UseQueryResult<Said<Board>>; inPlace?: boolean; next?: ReactNode };

/** One case with its live board, both read by the screen. `inPlace`: on the control room, where it brings its
 *  own title and moves into view when it opens. `next`: what the screen adds after the last step. */
export function CaseView({ caseQuery, boardQuery, inPlace = false, next }: Props) {
  const board = boardQuery.data;
  return (
    <Loaded query={caseQuery} what="the case">
      {(one) => !board ? <p role="status">Loading the board…</p> : <Steps key={one.id} inPlace={inPlace} next={next} one={one} board={board.ok ? board.body : null} lost={caseQuery.isError || boardQuery.isError} noBoard={!board.ok ? board.message : null} />}
    </Loaded>
  );
}
