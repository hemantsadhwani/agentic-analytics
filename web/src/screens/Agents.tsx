import { useQuery } from "@tanstack/react-query";
import { getAgents, towerKeys } from "@/api/tower";
import { Loaded } from "@/components/Loaded";
import { Page } from "@/components/Page";

/** One card per agent. */
export function Agents() {
  const agents = useQuery({ queryKey: towerKeys.agents, queryFn: getAgents });
  return (
    <Page title="Agents" intro="Each agent has one job, its own prompts, its limits and its test.">
      <Loaded query={agents} what="the agents" empty={(all) => (all.agents.length ? null : "No agent is described yet.")}>
        {(all) => (
          <ul className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
            {all.agents.map(({ manifest }) => (
              <li key={manifest.name} className="space-y-2 rounded-xl border bg-card p-4">
                <h2 className="text-lg font-semibold">{manifest.name}</h2>
                <p className="text-sm">{manifest.job}</p>
              </li>
            ))}
          </ul>
        )}
      </Loaded>
    </Page>
  );
}
