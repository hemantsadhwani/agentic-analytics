import { useQuery } from "@tanstack/react-query";
import { formatNumber, formatUsd } from "@agentic/console-kit/format";
import { Tile } from "@agentic/console-kit/tile";
import { getSummary, towerKeys } from "@/api/tower";
import { Loaded } from "@/components/Loaded";
import { Page } from "@/components/Page";

export const HEADLINE = "A multi-agent system that watches sales, explains what changed and proposes the next step. A person approves.";

/** The first screen: what the tower is doing now. */
export function ControlRoom() {
  const summary = useQuery({ queryKey: towerKeys.summary, queryFn: getSummary });
  return (
    <Page title="Control room" intro={HEADLINE}>
      <Loaded query={summary} what="the numbers of today">
        {(now) => (
          <section aria-label="Today" className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Tile label="Open cases" value={formatNumber(now.open_cases)} />
            <Tile label="Approvals waiting" value={formatNumber(now.approvals_waiting)} />
            <Tile label="Agents at work now" value={formatNumber(now.agents_at_work)} />
            <Tile label="Cost today" value={formatUsd(now.cost_today_usd)} />
          </section>
        )}
      </Loaded>
    </Page>
  );
}
