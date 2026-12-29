// The first screen, and the whole demo path: start a run, watch the cases appear, follow one to its ticket.
import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router";
import { formatNumber, formatUsd } from "@agentic/console-kit/format";
import { Tile } from "@agentic/console-kit/tile";
import { getSummary, towerKeys, type CaseList, type CaseSummary, type ReplayStarted } from "@/api/tower";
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

function Tiles({ busy }: { busy: boolean }) {
  const summary = useQuery({ queryKey: towerKeys.summary, queryFn: getSummary, refetchInterval: busy ? TILES_MS.busy : TILES_MS.quiet });
  return (
    <Loaded query={summary} what="the numbers of today">
      {(now) => (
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
  const firstIsOpen = openCase !== null && !chosen;
  const drawing = useRef<HTMLDivElement>(null);
  // On the press, and again when the first case is on the page: before that the page is too short to scroll.
  useEffect(() => {
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (started) drawing.current?.scrollIntoView({ block: "start", behavior: still ? "instant" : "smooth" });
  }, [started, firstIsOpen]);
  return (
    <Page title="Control room" intro={<span className="block text-balance">{HEADLINE}</span>}>
      <ReplayStart onStarted={start} />
      <Tiles busy={cases.some((each) => !atRest(each)) || started !== null} />
      <div ref={drawing}>
        <Drawing states={openCase ? partStates(openCase) : watching(started !== null)} />
      </div>
      <section aria-label="The cases" className="space-y-3">
        <Heading run={run} started={started} cases={cases} />
        <Loaded query={list} what="the cases" empty={() => (run || cases.length ? null : "There is no open case. Press the button to close a past month again.")}>
          {() => (cases.length ? <CaseCards cases={cases} openId={openId} onOpen={open} /> : <Watching started={started} />)}
        </Loaded>
      </section>
      {openId ? (
        <section aria-label="The open case">
          <CaseView id={openId} query={one} heading={openCase ? <h2 className="mb-2 text-2xl font-bold tracking-tight text-balance">{openCase.title}</h2> : null} />
        </section>
      ) : null}
      <FeedbackLine />
    </Page>
  );
}
