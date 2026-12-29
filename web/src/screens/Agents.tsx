import { useQuery, type UseQueryResult } from "@tanstack/react-query";
import { StatusPill } from "@agentic/console-kit/status-pill";
import { getAgents, getQuality, towerKeys, type Quality } from "@/api/tower";
import type { Said } from "@/api/long";
import { Loaded } from "@/components/Loaded";
import { Page } from "@/components/Page";
import { AgentCard } from "@/oversight/AgentCard";
import { percent, TALKS } from "@/words";

/** One card per agent, after the one part of the team that is no agent. */
export function Agents() {
  const agents = useQuery({ queryKey: towerKeys.agents, queryFn: getAgents });
  const quality = useQuery({ queryKey: towerKeys.quality, queryFn: getQuality });
  return (
    <Page title="Agents" intro="The work is divided on purpose. Each agent has one job, its own tools and limits, and its own test.">
      <Watcher />
      <WaysToTalk />
      <Loaded query={agents} what="the agents" empty={(all) => (all.agents.length ? null : "No agent is described yet.")}>
        {(all) => (
          <section aria-label="The agents" className="space-y-3">
            <p className="text-sm text-muted-foreground">Running now: <code>{all.release}</code></p>
            <ul className="grid items-start gap-4 lg:grid-cols-2">
              {all.agents.map((card) => <AgentCard key={card.manifest.name} card={card} lastScore={lastScore(quality, card.manifest.name)} />)}
            </ul>
            <WithoutStamp calls={all.calls_without_stamp} />
          </section>
        )}
      </Loaded>
    </Page>
  );
}

function Watcher() {
  return (
    <section aria-labelledby="watcher-h" className="space-y-1 rounded-xl border border-dashed p-4">
      <h2 id="watcher-h" className="flex flex-wrap items-center gap-2 text-lg font-semibold">
        The watcher <StatusPill tone="neutral">Code, not an agent</StatusPill>
      </h2>
      <p className="max-w-3xl text-sm text-ink2">
        It compares each closed month with its forecast range and opens a case for a real change. The comparison has one right answer, so no model is asked.
      </p>
    </section>
  );
}

function WaysToTalk() {
  return (
    <section aria-labelledby="talk-h" className="text-sm">
      <h2 id="talk-h" className="font-semibold">Four ways to talk</h2>
      <dl className="mt-1 grid gap-x-6 gap-y-1 sm:grid-cols-2">
        {Object.values(TALKS).map(({ name, means }) => (
          <div key={name} className="flex flex-wrap gap-x-1.5">
            <dt className="font-semibold first-letter:uppercase">{name}:</dt>
            <dd className="text-ink2">{means}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

/** The model calls whose trace does not say which agent, prompt and release made them. */
function WithoutStamp({ calls }: { calls: string[] }) {
  if (!calls.length) return null;
  return (
    <div className="text-sm text-muted-foreground">
      <p>A trace names the agent, the prompt and the release behind each model call. These calls are not traced that way yet:</p>
      <ul className="list-disc pl-5">{calls.map((call) => <li key={call}>{call}</li>)}</ul>
    </div>
  );
}

/** The newest score of one agent in words, or why there is none. */
function lastScore({ isError, data }: UseQueryResult<Said<Quality>>, agent: string): string {
  if (isError || data?.ok === false) return "not available now";
  if (!data) return "on its way";
  const newest = data.body.scores
    .filter((score) => score.agent === agent)
    .reduce<Quality["scores"][number] | null>((last, score) => (last && last.measured_at >= score.measured_at ? last : score), null);
  return newest ? `${percent(newest.score)} in ${newest.release}` : "not measured yet";
}
