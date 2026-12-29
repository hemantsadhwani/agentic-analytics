// Who does a step. The five labels are the architecture, so they look the same everywhere.
import { Bot, Code2, Network, User, Wrench, type LucideIcon } from "lucide-react";
import { StatusPill, type Tone } from "@agentic/console-kit/status-pill";

export type Doer = "code" | "agent" | "agents" | "other" | "tool" | "person";

const DOERS: Record<Doer, { text: string; short: string; icon: LucideIcon; tone: Tone }> = {
  code: { text: "code", short: "code", icon: Code2, tone: "neutral" },
  agent: { text: "agent", short: "agent", icon: Bot, tone: "info" },
  agents: { text: "agents", short: "agents", icon: Bot, tone: "info" },
  other: { text: "another team's agent (A2A)", short: "another team's agent", icon: Network, tone: "info" },
  tool: { text: "tool (MCP)", short: "tool (MCP)", icon: Wrench, tone: "neutral" },
  person: { text: "a person", short: "a person decides", icon: User, tone: "warn" },
};

/** The label for the drawing, where the protocol stands on the line between two boxes. */
export const shortName = (who: Doer): string => DOERS[who].short;

/** Who does this step: code, an agent, another team's agent, a tool or a person. */
export function Who({ who }: { who: Doer }) {
  const { text, icon: Icon, tone } = DOERS[who];
  return (
    <StatusPill tone={tone} className="gap-1.5 text-[13px] tracking-normal">
      <Icon aria-hidden className="size-3.5" />
      {text}
    </StatusPill>
  );
}
