// One case, step by step, as it happens: on the control room in place, and on its own page.
import type { ReactNode } from "react";
import type { UseQueryResult } from "@tanstack/react-query";
import { formatNumber } from "@agentic/console-kit/format";
import { StatusPill } from "@agentic/console-kit/status-pill";
import type { Said } from "@/api/long";
import type { Board, Case } from "@/api/tower";
import { Loaded } from "@/components/Loaded";
import { HandOff } from "./HandOff";
import { HowItRan } from "./HowItRan";
import { Investigation } from "./Investigation";
import { Proposal } from "./Proposal";
import { TicketStep } from "./TicketStep";
import { atRest, useBoard } from "./useTower";
import { Who } from "./Who";
import { factName, nowSentence } from "./words";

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

function Now({ one, board }: { one: Case; board: Board | null }) {
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border-l-4 border-primary bg-wash-info px-4 py-2">
      <p role="status" className="text-lg font-medium">{nowSentence(one, board)}</p>
      {one.status === "wait_for_person" ? <a href="#decision" className="font-medium text-primary underline">Go to the decision</a> : null}
    </div>
  );
}

type StepsProps = { one: Case; board: Board | null; /** a look failed, so this is an older state */ lost: boolean; /** why there is no board */ noBoard: string | null };

function Steps({ one, board, lost, noBoard }: StepsProps) {
  return (
    <div className="space-y-3">
      <Now one={one} board={board} />
      {lost ? <p role="alert" className="text-sm">The connection dropped. This is the last state seen; the page keeps trying.</p> : null}
      {noBoard ? <p role="alert" className="text-sm">The live board is not here: {noBoard}</p> : null}
      <WatcherSaw facts={one.facts ?? []} replay={!!one.replay_run} />
      <Investigation one={one} board={board} />
      <HandOff one={one} board={board} />
      <Proposal one={one} board={board} />
      <TicketStep one={one} board={board} />
      {atRest(one) ? <HowItRan one={one} board={board} /> : null}
    </div>
  );
}

/** The case that `query` reads, with its live board. `heading` stands above it. */
export function CaseView({ id, query, heading }: { id: string; query: UseQueryResult<Said<Case>>; heading?: ReactNode }) {
  const boardQuery = useBoard(id);
  const board = boardQuery.data;
  return (
    <>
      {heading}
      <Loaded query={query} what="the case">
        {(one) => <Steps one={one} board={board?.ok ? board.body : null} lost={query.isError || boardQuery.isError} noBoard={board && !board.ok ? board.message : null} />}
      </Loaded>
    </>
  );
}
