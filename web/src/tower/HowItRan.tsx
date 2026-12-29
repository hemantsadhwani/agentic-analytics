// The trace of one case in a few lines: which agents, on which prompt version, which release, at what cost.
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { formatUsd } from "@agentic/console-kit/format";
import { getAgents, towerKeys, type AgentCards, type Board, type Case } from "@/api/tower";

/** The folder names of the agents that worked on this case. */
function agentsOf(one: Case): string[] {
  const worked: [string, unknown][] = [["investigation", one.finding], ["demand_agent", one.review], ["action", one.action]];
  return worked.filter(([, result]) => result).map(([name]) => name);
}

/** Each agent's prompts with their hashes, but only when the cards are of the release that ran this case. */
function promptsOf(cards: AgentCards | null, one: Case): [agent: string, prompts: string][] {
  const same = cards?.release === one.release;
  return agentsOf(one).map((name) => {
    const card = same ? cards?.agents.find(({ manifest }) => manifest.name === name) : undefined;
    const prompts = Object.entries(card?.prompt_hashes ?? {}).map(([prompt, hash]) => `${prompt} @ ${hash}`);
    return [name.replaceAll("_", " "), prompts.join(", ") || "prompt version not shown"];
  });
}

const Fact = ({ name, children }: { name: string; children: React.ReactNode }) => (
  <div className="flex flex-wrap gap-x-2">
    <dt className="text-ink2">{name}</dt>
    <dd className="font-mono text-[13px] leading-6 break-all">{children}</dd>
  </div>
);

/** How this case ran, for somebody who asks "which version did that, and what did it cost?". */
export function HowItRan({ one, board }: { one: Case; board: Board | null }) {
  const agents = useQuery({ queryKey: towerKeys.agents, queryFn: getAgents });
  const cards = agents.data?.ok ? agents.data.body : null;
  return (
    <section aria-labelledby="how-it-ran" data-also={!!one.closed_as} className="rounded-xl border px-4 py-2.5 text-sm">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <h3 id="how-it-ran" className="text-base font-semibold">How this case ran</h3>
        <Link to="/ops" className="text-primary underline">See it in Operations</Link>
      </header>
      <dl className="mt-1 grid gap-x-8 gap-y-1 sm:grid-cols-2">
        {promptsOf(cards, one).map(([agent, prompts]) => <Fact key={agent} name={`Prompt of the ${agent}${agent.endsWith("agent") ? "" : " agent"}`}>{prompts}</Fact>)}
        <Fact name="Release">{one.release}</Fact>
        <Fact name="Model cost of this case">{board ? formatUsd(board.cost_usd) : "not known"}</Fact>
        <Fact name="Trace">{one.trace_id}</Fact>
      </dl>
    </section>
  );
}
