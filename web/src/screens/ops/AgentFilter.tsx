import { agentName } from "@/words";
import type { PromptCalls } from "./types";

/** One agent's prompts in one answer, with the version it ran. */
export function PromptsUsed({ calls }: { calls: PromptCalls[] }) {
  if (!calls.length) return <span className="text-muted-foreground">none</span>;
  return (
    <ul>
      {calls.map(({ prompt, hash }) => (
        <li key={prompt + hash}><code>{prompt || "no prompt file"}</code> <code className="text-xs text-muted-foreground">{hash}</code></li>
      ))}
    </ul>
  );
}

type Props = { agents: string[]; picked: string; onPick: (agent: string) => void };

/** Pick one agent, to see only the answers it worked on. */
export function AgentFilter({ agents, picked, onPick }: Props) {
  const choices = picked && !agents.includes(picked) ? [...agents, picked] : agents;
  if (!choices.length) return <p className="text-sm text-muted-foreground">No answer below names its agent yet, so there is no filter by agent.</p>;
  return (
    <div className="flex flex-wrap items-center gap-3 text-sm">
      <label htmlFor="ops-agent" className="font-semibold">Agent</label>
      <select id="ops-agent" value={picked} onChange={(event) => onPick(event.target.value)} className="h-11 rounded-md border border-input bg-card px-3">
        <option value="">All agents</option>
        {choices.map((agent) => <option key={agent} value={agent}>{agentName(agent)}</option>)}
      </select>
      <p className="text-muted-foreground">Filters the two lists below. The totals above count every agent.</p>
    </div>
  );
}
