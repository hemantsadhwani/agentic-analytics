// The first screen, and the whole demo path: start a run, watch the cases appear, follow one to its ticket.
import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router";
import { ArrowRight } from "lucide-react";
import { Button } from "@agentic/console-kit/button";
import { formatNumber, formatUsd } from "@agentic/console-kit/format";
import { Tile } from "@agentic/console-kit/tile";
import { towerKeys, type Board, type Case, type CaseList, type CaseSummary, type ReplayStarted, type Summary } from "@/api/tower";
import { Loaded } from "@/components/Loaded";
import { Page } from "@/components/Page";
import { CaseCards } from "@/tower/CaseCards";
import { CaseView } from "@/tower/CaseView";
import { Drawing } from "@/tower/Drawing";
import { FeedbackLine } from "@/tower/FeedbackLine";
import { partStates, watching } from "@/tower/parts";
import { ReplayStart } from "@/tower/ReplayStart";
import { brokenRow, saidYes } from "@/tower/stages";
import { atRest, useCases, useCaseWithBoard, useClock, useSummary } from "@/tower/useTower";
import { monthName } from "@/words";

export const HEADLINE = "A multi-agent system that watches sales, explains what changed and proposes the next step. A person approves.";

const MOST_CARDS = 5; // as many as one run opens
/** New cases may still appear this long after the button was pressed: the first look of a day starts cold. */
const CASES_APPEAR_MS = 120_000;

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
  const summary = useSummary(busy);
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

/** The run's cases as the service orders them: the biggest miss first. Without a run: the newest open ones. */
function casesToShow({ cases }: CaseList, run: string): CaseSummary[] {
  return cases.filter((one) => (run ? one.replay_run === run : one.status !== "close")).slice(0, MOST_CARDS);
}

/** The cards with the open case as it is now: it is read more often than the list. */
function upToDate(cases: CaseSummary[], open: Case | null, board: Board | null) {
  if (!open) return cases;
  const yes_kept = saidYes(open) && brokenRow(board)?.step === "act"; // before that, the ticket tool is at work
  const now = { status: open.status, closed_as: open.closed_as ?? null, decision: open.decision, yes_kept };
  return cases.map((one) => (one.id === open.id ? { ...one, ...now } : one));
}

/** What stands in for the cards while the run has no case. */
function noCaseYet(started: ReplayStarted | null, inTime: boolean): string {
  if (!started) return "No case of this replay is here. A replay is shown only to whoever started it, and for 7 days. Press the button to start your own.";
  if (!inTime) return "The watcher has opened no case in two minutes, so something is wrong with this run. Press the button to start another one.";
  return `Code is comparing ${monthName(started.month)} with its forecast. Each line of sales outside its range opens a case.`;
}

const Watching = ({ words }: { words: string }) => <p role="status" className="rounded-lg border-l-4 border-primary bg-wash-info px-4 py-3 text-lg">{words}</p>;

function Heading({ run, started, cases }: { run: string; started: ReplayStarted | null; cases: CaseSummary[] }) {
  const month = started?.month ?? cases[0]?.month;
  return (
    <header className="flex flex-wrap items-baseline justify-between gap-x-4">
      <h2 className="text-xl font-semibold">{run ? `Replay of ${month ? monthName(month) : "a past month"}: the cases` : "Open cases"}</h2>
      <Link to="/cases" className="text-primary underline">All cases</Link>
    </header>
  );
}

/** When the open case ended without a ticket and another one waits: the way to that one. */
function NextCase({ open, cases, onOpen }: { open: Case | null; cases: CaseSummary[]; onOpen: (id: string) => void }) {
  const next = cases.find((one) => one.status === "wait_for_person" && !one.yes_kept && one.id !== open?.id);
  if (!open?.closed_as || open.ticket || !next) return null;
  return (
    <p className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border bg-card px-4 py-2">
      <span><strong>Another case needs a person:</strong> {next.title}</span>
      <Button type="button" className="ml-auto h-11" onClick={() => onOpen(next.id)}>Open this case <ArrowRight aria-hidden /></Button>
    </p>
  );
}

/** The tiles are read once more when the open case comes to rest, and when nothing runs any more: after that
 *  nothing asks for them. */
function useLastNumbers(busy: boolean, openRuns: boolean) {
  const client = useQueryClient();
  const before = useRef({ busy, openRuns });
  useEffect(() => {
    const ended = (before.current.busy && !busy) || (before.current.openRuns && !openRuns);
    before.current = { busy, openRuns };
    if (ended) void client.invalidateQueries({ queryKey: towerKeys.summary });
  }, [client, busy, openRuns]);
}

/** The first screen: what the tower is doing now. */
export function ControlRoom() {
  const { run, started, chosen, start, open } = useRun();
  const inTime = useClock(started !== null) - (started?.at ?? 0) < CASES_APPEAR_MS;
  const watcherWorks = started !== null && inTime;
  const list = useCases((now) => watcherWorks && casesToShow(now, run).length === 0);
  const listed = list.data?.ok ? casesToShow(list.data.body, run) : [];
  const openId = chosen || (run ? (listed[0]?.id ?? "") : "");
  const { caseQuery, boardQuery } = useCaseWithBoard(openId);
  const openCase = caseQuery.data?.ok ? caseQuery.data.body : null;
  const board = boardQuery.data?.ok ? boardQuery.data.body : null;
  const cases = upToDate(listed, openCase, board);
  const busy = cases.some((each) => !atRest(each)) || (watcherWorks && cases.length === 0);
  useLastNumbers(busy, openCase !== null && !atRest(openCase));
  return (
    <Page title="Control room" intro={<span className="block text-balance">{HEADLINE}</span>}>
      <div className="space-y-3">
        <ReplayStart onStarted={start} />
        <Tiles busy={busy} low={run !== "" || openId !== ""} />
        <div data-stop>
          <Drawing states={openCase ? partStates(openCase, board) : watching(watcherWorks)} />
        </div>
        <section aria-label="The cases" data-stop className="space-y-1.5">
          <Heading run={run} started={started} cases={cases} />
          <Loaded query={list} what="the cases" empty={() => (run || cases.length ? null : "There is no open case. Press the button to close a past month again.")}>
            {() => (cases.length ? <CaseCards cases={cases} openId={openId} onOpen={open} sameMonth={run !== ""} /> : <Watching words={noCaseYet(started, inTime)} />)}
          </Loaded>
        </section>
        {openId ? (
          <section aria-label="The open case">
            <CaseView caseQuery={caseQuery} boardQuery={boardQuery} inPlace next={<NextCase open={openCase} cases={cases} onOpen={open} />} />
          </section>
        ) : null}
        <FeedbackLine />
      </div>
    </Page>
  );
}
