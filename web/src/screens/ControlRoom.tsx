// The first screen, and the whole demo path: start a run, watch the cases appear, follow one to its ticket.
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router";
import { formatNumber, formatUsd } from "@agentic/console-kit/format";
import { Tile } from "@agentic/console-kit/tile";
import { getSummary, towerKeys, type CaseList, type CaseSummary, type ReplayStarted, type Summary } from "@/api/tower";
import { Loaded } from "@/components/Loaded";
import { Page } from "@/components/Page";
import { CaseCards } from "@/tower/CaseCards";
import { CaseView } from "@/tower/CaseView";
import { Drawing } from "@/tower/Drawing";
import { FeedbackLine } from "@/tower/FeedbackLine";
import { partStates, watching } from "@/tower/parts";
import { ReplayStart } from "@/tower/ReplayStart";
import { atRest, useCase, useCases, useClock } from "@/tower/useTower";
import { monthName } from "@/tower/words";

export const HEADLINE = "A multi-agent system that watches sales, explains what changed and proposes the next step. A person approves.";

const MOST_CARDS = 5; // as many as one run opens
const TILES_MS = { busy: 3000, quiet: 30_000 };
/** New cases may still appear this long after the button was pressed. */
const CASES_APPEAR_MS = 30_000;

/** The four numbers in one line, when a case needs the room. */
function LowTiles({ now }: { now: Summary }) {
  const numbers = [["Open cases", formatNumber(now.open_cases)], ["Approvals waiting", formatNumber(now.approvals_waiting)], ["Agents at work now", formatNumber(now.agents_at_work)], ["Cost today", formatUsd(now.cost_today_usd)]];
  return (
    <dl aria-label="Today" className="grid grid-cols-2 gap-x-6 gap-y-1 rounded-xl border bg-card px-4 py-1.5 lg:grid-cols-4">
      {numbers.map(([name, value]) => (
        <div key={name} className="flex items-baseline gap-2">
          <dd className="order-first text-lg font-bold tabular-nums">{value}</dd>
          <dt className="text-sm text-muted-foreground">{name}</dt>
        </div>
      ))}
    </dl>
  );
}

function Tiles({ busy, low }: { busy: boolean; low: boolean }) {
  const summary = useQuery({ queryKey: towerKeys.summary, queryFn: getSummary, refetchInterval: busy ? TILES_MS.busy : TILES_MS.quiet });
  return (
    <Loaded query={summary} what="the numbers of today">
      {(now) => low ? <LowTiles now={now} /> : (
        <section aria-label="Today" className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Tile label="Open cases" value={formatNumber(now.open_cases)} />
          <Tile label="Approvals waiting" value={formatNumber(now.approvals_waiting)} />
          <Tile label="Agents at work now" value={formatNumber(now.agents_at_work)} />
          <Tile label="Cost today" value={formatUsd(now.cost_today_usd)} />
        </section>
      )}
    </Loaded>
  );
}

/** The run in the address (so a reload keeps it), and the case that is open. */
function useRun() {
  const [params, setParams] = useSearchParams();
  const [started, setStarted] = useState<(ReplayStarted & { at: number }) | null>(null);
  const run = params.get("run") ?? "";
  const put = (name: "run" | "case", value: string) => {
    if (name === "run") params.delete("case");
    params.set(name, value);
    setParams(params, { replace: true, preventScrollReset: true });
  };
  return {
    run,
    started: started?.run_id === run ? started : null,
    chosen: params.get("case") ?? "",
    start: (body: ReplayStarted) => {
      setStarted({ ...body, at: Date.now() });
      put("run", body.run_id);
    },
    open: (id: string) => put("case", id),
  };
}

/** The run's cases in the order they appeared; without a run, the newest cases that are still open. */
function casesToShow({ cases }: CaseList, run: string): CaseSummary[] {
  if (run) return cases.filter((one) => one.replay_run === run).reverse().slice(0, MOST_CARDS);
  return cases.filter((one) => one.status !== "close").slice(0, MOST_CARDS);
}

/** What the watcher does until the first case appears. */
function Watching({ started }: { started: ReplayStarted | null }) {
  return (
    <p role="status" className="rounded-lg border-l-4 border-primary bg-wash-info px-4 py-3 text-lg">
      {started
        ? `Code is comparing ${monthName(started.month)} with its forecast. Each line of sales outside its range opens a case.`
        : "No case of this replay is here yet."}
    </p>
  );
}

function Heading({ run, started, cases }: { run: string; started: ReplayStarted | null; cases: CaseSummary[] }) {
  const month = started?.month ?? cases[0]?.month;
  return (
    <header className="flex flex-wrap items-baseline justify-between gap-x-4">
      <h2 className="text-xl font-semibold">{run ? `Replay of ${month ? monthName(month) : "a past month"}: the cases` : "Open cases"}</h2>
      <Link to="/cases" className="text-primary underline">All cases</Link>
    </header>
  );
}

/** The first screen: what the tower is doing now. */
export function ControlRoom() {
  const { run, started, chosen, start, open } = useRun();
  const sinceStart = useClock(started !== null) - (started?.at ?? 0);
  const list = useCases(started !== null && sinceStart < CASES_APPEAR_MS);
  const cases = list.data?.ok ? casesToShow(list.data.body, run) : [];
  const openId = chosen || (run ? (cases[0]?.id ?? "") : "");
  const one = useCase(openId);
  const openCase = one.data?.ok ? one.data.body : null;
  return (
    <Page title="Control room" intro={<span className="block text-balance">{HEADLINE}</span>}>
      <div className="space-y-3">
        <ReplayStart onStarted={start} />
        <Tiles busy={cases.some((each) => !atRest(each)) || started !== null} low={run !== "" || openId !== ""} />
        <div data-stop>
          <Drawing states={openCase ? partStates(openCase) : watching(started !== null)} />
        </div>
        <section aria-label="The cases" data-stop className="space-y-1.5">
          <Heading run={run} started={started} cases={cases} />
          <Loaded query={list} what="the cases" empty={() => (run || cases.length ? null : "There is no open case. Press the button to close a past month again.")}>
            {() => (cases.length ? <CaseCards cases={cases} openId={openId} onOpen={open} sameMonth={run !== ""} /> : <Watching started={started} />)}
          </Loaded>
        </section>
        {openId ? (
          <section aria-label="The open case">
            <CaseView id={openId} query={one} inPlace />
          </section>
        ) : null}
        <FeedbackLine />
      </div>
    </Page>
  );
}
