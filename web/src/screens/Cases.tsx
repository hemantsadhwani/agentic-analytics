import { Link, useSearchParams } from "react-router";
import { StatusPill } from "@agentic/console-kit/status-pill";
import { cn } from "@agentic/console-kit/cn";
import type { CaseSummary } from "@/api/tower";
import { Loaded } from "@/components/Loaded";
import { Page } from "@/components/Page";
import { utcTime } from "@/components/time";
import { CaseStatus } from "@/tower/CaseCards";
import { atRest, useCases } from "@/tower/useTower";

type Filter = Record<string, { text: string; keeps: (one: CaseSummary) => boolean }>;

const STATES: Filter = {
  all: { text: "All", keeps: () => true },
  waiting: { text: "Waiting for a person", keeps: (one) => one.status === "wait_for_person" && !one.yes_kept },
  running: { text: "Running", keeps: (one) => !atRest(one) },
  closed: { text: "Closed", keeps: (one) => one.status === "close" },
};
const SOURCES: Filter = {
  all: { text: "Live and replay", keeps: () => true },
  live: { text: "Live", keeps: (one) => !one.replay_run },
  replay: { text: "Replay", keeps: (one) => !!one.replay_run },
};

/** One row of choices, kept in the address under `name`, so a filtered list can be linked. */
function useFilter(name: string, filter: Filter) {
  const [params, setParams] = useSearchParams();
  const asked = params.get(name) ?? "all";
  const chosen = asked in filter ? asked : "all";
  const choose = (choice: string) => {
    if (choice === "all") params.delete(name);
    else params.set(name, choice);
    setParams(params, { replace: true });
  };
  return { chosen, choose, keeps: (one: CaseSummary) => filter[chosen]?.keeps(one) ?? true };
}

function Choices({ label, filter, chosen, onChoose }: { label: string; filter: Filter; chosen: string; onChoose: (choice: string) => void }) {
  return (
    <div role="group" aria-label={label} className="flex flex-wrap gap-2">
      {Object.entries(filter).map(([choice, { text }]) => (
        <button
          key={choice}
          type="button"
          aria-pressed={choice === chosen}
          onClick={() => onChoose(choice)}
          className={cn("min-h-11 cursor-pointer rounded-full border-2 px-4 font-medium hover:border-primary", choice === chosen ? "border-primary bg-wash-info" : "bg-card text-ink2")}
        >
          {text}
        </button>
      ))}
    </div>
  );
}

function CaseRow({ one }: { one: CaseSummary }) {
  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3">
      <Link to={`/cases/${encodeURIComponent(one.id)}`} className="min-w-64 flex-1 font-medium text-primary underline-offset-2 hover:underline">
        {one.title}
      </Link>
      <StatusPill tone="neutral" className="text-[13px] tracking-normal">{one.replay_run ? "Replay" : "Live"}</StatusPill>
      <CaseStatus one={one} />
      <span className="text-sm text-ink2 tabular-nums">Opened {utcTime(one.opened_at)}</span>
    </li>
  );
}

/** Every case the caller may see. */
export function Cases() {
  const cases = useCases();
  const state = useFilter("state", STATES);
  const source = useFilter("source", SOURCES);
  return (
    <Page title="Cases" intro="One case is one line of sales and one month that needs a look. You see the live cases and the replays you started.">
      <Loaded query={cases} what="the cases" empty={(list) => (list.cases.length ? null : "There is no case yet.")}>
        {(list) => {
          const shown = list.cases.filter((one) => state.keeps(one) && source.keeps(one));
          return (
            <>
              <div className="flex flex-wrap gap-x-8 gap-y-3">
                <Choices label="State" filter={STATES} chosen={state.chosen} onChoose={state.choose} />
                <Choices label="Where from" filter={SOURCES} chosen={source.chosen} onChoose={source.choose} />
              </div>
              {shown.length ? (
                <ul aria-label="Cases" className="divide-y rounded-lg border bg-card">{shown.map((one) => <CaseRow key={one.id} one={one} />)}</ul>
              ) : (
                <p className="text-muted-foreground">No case fits this choice.</p>
              )}
            </>
          );
        }}
      </Loaded>
    </Page>
  );
}
