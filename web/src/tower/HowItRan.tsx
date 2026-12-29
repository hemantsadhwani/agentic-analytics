// The trace of one case in a few lines: which agents, on which prompt version, which release, at what cost.
import { Link } from "react-router";
import { formatUsd } from "@agentic/console-kit/format";
import { useAnswer } from "@/api/answer";
import { getAgents, towerKeys, type AgentCard, type AgentCards, type Board, type Case } from "@/api/tower";
import { agentName } from "@/words";

const NOT_SHOWN = "prompt version not shown";
const NOT_READ_YET = "reading the prompt version…";

/** An agent's prompts and the skills that hold more of them, each with its hash. */
function promptsOf(card: AgentCard | undefined): string {
  const stamped = (hashes: Record<string, string> = {}) => Object.entries(hashes).map(([name, hash]) => `${name} @ ${hash}`);
  const prompts = stamped(card?.prompt_hashes);
  const skills = stamped(card?.skill_hashes).map((skill) => `skill ${skill}`);
  return [...prompts, ...skills].join(", ") || NOT_SHOWN;
}

/** The agents that worked on this case, each with what it ran on. The case itself keeps the prompt and the model of
 *  its ticket. The others come from the cards, but only when those are of the release that ran this case. */
function agentsOf(one: Case, cards: AgentCards | null, reading: boolean): [agent: string, ranOn: string][] {
  const cardOf = (name: string) => (cards?.release === one.release ? cards.agents.find(({ manifest }) => manifest.name === name) : undefined);
  const versionOf = (name: string) => (reading ? NOT_READ_YET : promptsOf(cardOf(name)));
  const agents: [string, string][] = [];
  if (one.finding) agents.push(["investigation", versionOf("investigation")]);
  if (one.review) agents.push(["demand_agent", versionOf("demand_agent")]);
  if (one.action) agents.push(["action", one.action.prompt_hash ? `ticket @ ${one.action.prompt_hash}, ${one.action.model}` : NOT_SHOWN]);
  return agents;
}

const Fact = ({ name, children }: { name: string; children: React.ReactNode }) => (
  <div className="flex flex-wrap gap-x-2">
    <dt className="text-ink2">{name}</dt>
    <dd className="font-mono text-[13px] leading-6 break-all">{children}</dd>
  </div>
);

/** How this case ran, for somebody who asks "which version did that, and what did it cost?". */
export function HowItRan({ one, board }: { one: Case; board: Board | null }) {
  const { data: cards } = useAnswer(towerKeys.agents, getAgents);
  return (
    <section aria-labelledby="how-it-ran" data-also={!!one.closed_as} className="rounded-xl border px-4 py-2.5 text-sm">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <h3 id="how-it-ran" className="text-base font-semibold">How this case ran</h3>
        {one.finding ? <Link to="/ops?agent=investigation" className="text-primary underline">The investigation agent in Operations</Link> : null}
      </header>
      <dl className="mt-1 grid gap-x-8 gap-y-1 sm:grid-cols-2">
        {agentsOf(one, cards?.ok ? cards.body : null, !cards).map(([agent, ranOn]) => <Fact key={agent} name={agentName(agent)}>{ranOn}</Fact>)}
        <Fact name="Release">{one.release}</Fact>
        <Fact name="Model cost of this case">{board ? formatUsd(board.cost_usd) : "not known"}</Fact>
        <Fact name="Trace">{one.trace_id}</Fact>
      </dl>
    </section>
  );
}
