import type { ReactNode } from "react";
import { Link } from "react-router";
import { Eye, PencilLine } from "lucide-react";
import { formatNumber, formatUsd } from "@agentic/console-kit/format";
import { StatusPill } from "@agentic/console-kit/status-pill";
import type { AgentCard as Card } from "@/api/tower";
import { FilePath } from "@/components/FilePath";
import { agentName, percent, TALKS, WHY_PATTERN } from "@/words";

type Manifest = Card["manifest"];
const NONE = <span className="text-muted-foreground">None</span>;

function Fact({ name, children }: { name: string; children: ReactNode }) {
  return (
    <div className="grid gap-1 border-t border-grid py-2.5 sm:grid-cols-[7rem_1fr] sm:gap-3">
      <dt className="text-muted-foreground">{name}</dt>
      <dd className="min-w-0 space-y-1">{children}</dd>
    </div>
  );
}

function Tools({ tools }: { tools: Manifest["tools"] }) {
  if (!tools.length) return NONE;
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1">
      {tools.map(({ name, access }) => (
        <li key={name} className="flex flex-wrap items-center gap-1.5">
          <code className="break-all">{name}</code>
          <StatusPill tone={access === "write" ? "warn" : "neutral"} className="gap-1">
            {access === "write" ? <PencilLine aria-hidden className="size-3" /> : <Eye aria-hidden className="size-3" />}
            {access === "write" ? "writes" : "reads"}
          </StatusPill>
        </li>
      ))}
    </ul>
  );
}

/** Files that a model reads, each with the hash of this release's text. */
function Stamped({ names, hashes }: { names: string[]; hashes: Card["prompt_hashes"] }) {
  if (!names.length) return NONE;
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1">
      {names.map((name) => (
        <li key={name}>
          <code>{name}</code> <code className="text-xs text-muted-foreground">{hashes[name] ?? "no hash"}</code>
        </li>
      ))}
    </ul>
  );
}

/** What one run may take. Some agents have no dollar limit for a run: a limit for the day holds them. */
function RunLimits({ limits: { steps, cost_usd, seconds } }: Pick<Manifest, "limits">) {
  const dollars = cost_usd === "none" ? null : `${formatUsd(cost_usd)}, `;
  return (
    <>
      <p>{formatNumber(steps)} steps, {dollars}{formatNumber(seconds)} seconds</p>
      {dollars ? null : <p className="text-muted-foreground">Dollars: none for one run. A daily limit applies instead.</p>}
    </>
  );
}

function LastDay({ card: { manifest, numbers } }: { card: Card }) {
  if (!numbers) return <span className="text-muted-foreground">No numbers yet</span>;
  const parts = [
    ["Runs", formatNumber(numbers.runs)],
    ["Errors", formatNumber(numbers.errors)],
    ["Median time", numbers.p50_seconds === null ? "not measured" : `${formatNumber(numbers.p50_seconds)} s`],
    ["Model cost", formatUsd(numbers.cost_usd)],
  ];
  return (
    <>
      <ul className="flex flex-wrap gap-x-4 gap-y-1 tabular-nums">
        {parts.map(([name, value]) => <li key={name}>{name}: <b>{value}</b></li>)}
      </ul>
      <Link to={`/ops?agent=${encodeURIComponent(manifest.name)}`} className="text-primary underline underline-offset-2">
        See the answers of {agentName(manifest.name)}
      </Link>
    </>
  );
}

/** One agent: its job, how it works and why so, what it may use, how it is tested, and its last day.
 *  `lastScore` is in words, because a missing score has a reason too. */
export function AgentCard({ card, lastScore }: { card: Card; lastScore: string }) {
  const { manifest } = card;
  return (
    <li className="rounded-xl border bg-card p-5">
      <article aria-labelledby={`agent-${manifest.name}`}>
        <h2 id={`agent-${manifest.name}`} className="text-lg font-semibold">{agentName(manifest.name)}</h2>
        <p className="text-sm text-muted-foreground">
          <code>{manifest.name}</code> · owned by {agentName(manifest.owner)}
        </p>
        <p className="my-3">{manifest.job}</p>
        <dl className="text-sm">
          <Fact name="How it works">
            <ul className="space-y-1">
              {manifest.pattern.map((one) => <li key={one}><b>{one.charAt(0).toUpperCase() + one.slice(1)}.</b> {WHY_PATTERN[one]}</li>)}
            </ul>
          </Fact>
          <Fact name="Tools"><Tools tools={manifest.tools} /></Fact>
          <Fact name="Talks to">
            {manifest.talks_to.length ? (
              <ul>{manifest.talks_to.map(({ who, how }) => <li key={who + how}>{agentName(who)}, over {TALKS[how].name}</li>)}</ul>
            ) : NONE}
          </Fact>
          <Fact name="Test">
            <p>Last score: <b>{lastScore}</b> · pass mark {percent(manifest.eval.pass_mark)}</p>
            <p className="text-xs text-muted-foreground"><FilePath path={manifest.eval.set} /></p>
          </Fact>
          <Fact name="Last 24 hours"><LastDay card={card} /></Fact>
          <Fact name="Limits of a run">
            <RunLimits limits={manifest.limits} />
          </Fact>
        </dl>
        <details className="border-t border-grid text-sm">
          <summary className="cursor-pointer py-3 font-medium text-primary">Models, prompts and skills</summary>
          <dl>
            <Fact name="Models">
              <ul className="space-y-1">
                {manifest.models.map(({ id, used_for }) => <li key={id}><code className="break-all">{id}</code>: {used_for}</li>)}
              </ul>
            </Fact>
            <Fact name="Prompts"><Stamped names={manifest.prompts} hashes={card.prompt_hashes} /></Fact>
            <Fact name="Skills"><Stamped names={manifest.skills ?? []} hashes={card.skill_hashes} /></Fact>
          </dl>
        </details>
      </article>
    </li>
  );
}
