import { Fragment, type ReactNode } from "react";
import { Link } from "react-router";
import { Eye, PencilLine } from "lucide-react";
import { formatNumber, formatUsd } from "@agentic/console-kit/format";
import { StatusPill } from "@agentic/console-kit/status-pill";
import type { AgentCard as Card } from "@/api/tower";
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

function Prompts({ card: { manifest, prompt_hashes } }: { card: Card }) {
  const skills = manifest.skills ?? [];
  return (
    <>
      {manifest.prompts.length ? (
        <ul className="flex flex-wrap gap-x-4 gap-y-1">
          {manifest.prompts.map((name) => (
            <li key={name}>
              <code>{name}</code> <code className="text-xs text-muted-foreground">{prompt_hashes[name] ?? "no hash"}</code>
            </li>
          ))}
        </ul>
      ) : null}
      {skills.length ? <p>In its skills: {skills.join(", ")}</p> : null}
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

/** A file path that breaks after a slash, never inside a name. */
function FilePath({ path }: { path: string }) {
  return <code>{path.split("/").map((name, at) => <Fragment key={at}>{at ? <>/<wbr /></> : null}{name}</Fragment>)}</code>;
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
            {formatNumber(manifest.limits.steps)} steps, {formatUsd(manifest.limits.cost_usd)}, {formatNumber(manifest.limits.seconds)} seconds
          </Fact>
        </dl>
        <details className="border-t border-grid text-sm">
          <summary className="cursor-pointer py-3 font-medium text-primary">Models and prompts</summary>
          <dl>
            <Fact name="Models">
              <ul className="space-y-1">
                {manifest.models.map(({ id, used_for }) => <li key={id}><code className="break-all">{id}</code>: {used_for}</li>)}
              </ul>
            </Fact>
            <Fact name="Prompts"><Prompts card={card} /></Fact>
          </dl>
        </details>
      </article>
    </li>
  );
}
