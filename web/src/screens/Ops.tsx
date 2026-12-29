// "Operations" (ADR-0037): the public view of this deployment's own traces. The service reads
// its metrics and logs (cached a few minutes) and sends counts, times and model cost only: no
// question text, no user id. A row opens that answer's trace in the same waterfall the answer
// pages draw. The full operator dashboard and the alarms stay in Amazon CloudWatch.
import { useState } from "react";
import { useSearchParams } from "react-router";
import { Activity, CircleX } from "lucide-react";
import { formatNumber, formatUsd } from "@agentic/console-kit/format";
import { TraceBlock } from "@/blocks/components/TraceBlock";
import { StatusPill } from "@agentic/console-kit/status-pill";
import { Tile } from "@agentic/console-kit/tile";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@agentic/console-kit/table";
import { cn } from "@agentic/console-kit/cn";
import { utcTime } from "@/components/time";
import { agentName } from "@/words";
import { AgentFilter, PromptsUsed } from "./ops/AgentFilter";
import { agentsOf } from "./ops/agents";
import type { OpsRow, OpsView } from "./ops/types";
import { useOps, useOpsTrace } from "./ops/useOps";

const ROUTE_NAME: Record<string, string> = {
  sql: "SQL",
  documents: "Documents",
  forecast: "Forecast",
  graph: "Graph",
  investigate: "Investigation",
  review: "Forecast review",
  case_investigate: "Case investigation",
  case_review: "Case forecast review",
  case_propose: "Case ticket draft",
};
const routeName = (r: string) => ROUTE_NAME[r] ?? r;
const secs = (v: number | null) => (v === null ? "–" : `${formatNumber(v)} s`);

function Tiles({ v }: { v: OpsView }) {
  const t = v.totals;
  return (
    <section aria-label="Totals" className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
      <Tile label="Answers" value={formatNumber(t.answers)} />
      <Tile label="Errors" value={formatNumber(t.errors)} />
      <Tile label="Median time (p50)" value={secs(t.p50_s)} />
      <Tile label="Slow answers (p95)" value={secs(t.p95_s)} />
      <Tile label="Model cost" value={formatUsd(t.cost_usd)} />
      <Tile label="Model calls" value={formatNumber(t.model_calls)} />
    </section>
  );
}

function ByRoute({ v }: { v: OpsView }) {
  if (!v.by_route.length) return null;
  return (
    <section aria-labelledby="ops-routes" className="space-y-2">
      <h2 id="ops-routes" className="text-lg font-semibold">By route</h2>
      <Table aria-labelledby="ops-routes">
        <TableHeader>
          <TableRow>
            <TableHead>Route</TableHead>
            <TableHead className="text-right">Answers</TableHead>
            <TableHead className="text-right">Median time</TableHead>
            <TableHead className="text-right">Model cost</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {v.by_route.map((r) => (
            <TableRow key={r.route}>
              <TableCell>{routeName(r.route)}</TableCell>
              <TableCell className="text-right tabular-nums">{formatNumber(r.answers)}</TableCell>
              <TableCell className="text-right tabular-nums">{secs(r.p50_s)}</TableCell>
              <TableCell className="text-right tabular-nums">{formatUsd(r.cost_usd)}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </section>
  );
}

type RowsProps = { id: string; title: string; all: OpsRow[]; agent: string; picked: string | null; onPick: (r: OpsRow) => void };

/** One list of answers. With an agent picked: only the answers it worked on, and its prompts in each. */
function Rows({ id, title, all, agent, picked, onPick }: RowsProps) {
  const callsOf = (r: OpsRow) => r.calls_by_prompt.filter((calls) => calls.agent === agent);
  const rows = agent ? all.filter((r) => agentsOf(r).includes(agent)) : all;
  return (
    <section aria-labelledby={id} className="min-w-0 space-y-2">
      <h2 id={id} className="text-lg font-semibold">{title}</h2>
      {rows.length ? (
        <Table aria-labelledby={id}>
          <TableHeader>
            <TableRow>
              <TableHead>Time</TableHead>
              <TableHead>Route</TableHead>
              <TableHead>Status</TableHead>
              <TableHead className="text-right">Seconds</TableHead>
              <TableHead className="text-right">Cost</TableHead>
              <TableHead className="text-right">Spans</TableHead>
              {agent ? <TableHead>Its prompts</TableHead> : null}
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((r) => (
              <TableRow
                key={r.key}
                data-row={r.key}
                data-error={r.error ? "true" : undefined}
                className={cn("cursor-pointer", r.error && "bg-wash-bad/60", picked === r.key && "bg-accent")}
                onClick={() => onPick(r)}
              >
                <TableCell>
                  <button
                    type="button"
                    className="text-left text-primary underline-offset-2 hover:underline"
                    aria-pressed={picked === r.key}
                    aria-label={`Show the trace of the ${routeName(r.route)} answer at ${utcTime(r.at)}`}
                    onClick={(e) => {
                      e.stopPropagation();
                      onPick(r);
                    }}
                  >
                    {utcTime(r.at)}
                  </button>
                </TableCell>
                <TableCell>{routeName(r.route)}</TableCell>
                <TableCell>
                  {r.error ? (
                    <span className="inline-flex items-center gap-1 font-semibold text-bad">
                      <CircleX aria-hidden className="size-3.5" />
                      {r.status || "error"}
                    </span>
                  ) : (
                    r.status
                  )}
                </TableCell>
                <TableCell className="text-right tabular-nums">{formatNumber(r.seconds)}</TableCell>
                <TableCell className="text-right tabular-nums">{formatUsd(r.cost_usd)}</TableCell>
                <TableCell className="text-right tabular-nums">{formatNumber(r.spans)}</TableCell>
                {agent ? <TableCell><PromptsUsed calls={callsOf(r)} /></TableCell> : null}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      ) : (
        <p className="text-sm text-muted-foreground">{agent ? `${agentName(agent)} worked on none of these answers.` : "No answers in this window."}</p>
      )}
    </section>
  );
}

function PickedTrace({ row }: { row: OpsRow }) {
  const q = useOpsTrace(row.key);
  return (
    <section aria-label="The picked answer's trace" className="space-y-2" data-testid="ops-trace">
      <h2 className="text-lg font-semibold">
        Trace of the {routeName(row.route)} answer at {utcTime(row.at)}
      </h2>
      {q.isPending ? (
        <p className="text-sm text-muted-foreground" role="status">Loading the trace…</p>
      ) : q.isError || !q.data || !q.data.ok ? (
        <p className="text-sm text-muted-foreground" role="status">
          {q.data && !q.data.ok && q.data.gone ? "That trace is no longer kept." : "Could not load that trace just now."}
        </p>
      ) : (
        <TraceBlock key={row.key} block={q.data.view.trace} defaultOpen />
      )}
    </section>
  );
}

export function Ops() {
  const ops = useOps();
  const [picked, setPicked] = useState<OpsRow | null>(null);
  const [params, setParams] = useSearchParams();
  const agent = params.get("agent") ?? "";
  const v = ops.data;
  const agents = [...new Set(v ? [...v.slowest, ...v.recent].flatMap(agentsOf) : [])].sort();

  function pickAgent(name: string) {
    setPicked(null);
    setParams(name ? { agent: name } : {}, { replace: true });
  }

  return (
    <div className="mx-auto max-w-6xl space-y-8 px-6 pt-12 pb-16">
      <header className="space-y-2">
        <h1 className="flex flex-wrap items-center gap-2 text-3xl font-bold tracking-tight">
          <Activity aria-hidden className="size-7 text-primary" />
          Operations · live from this deployment
        </h1>
        <p className="max-w-3xl text-ink2">
          Every question leaves a trace, and so does each step of a case that an agent worked on (OpenTelemetry). These are the last {v?.window_hours ?? 24} hours: counts, time and model cost. No question
          text, no user ids.
        </p>
        {v?.updated_at ? (
          <p className="text-xs text-muted-foreground">
            Updated {utcTime(v.updated_at)} · refreshes every 30 seconds
          </p>
        ) : null}
      </header>

      {ops.isError ? (
        <p className="text-sm text-muted-foreground" role="status">
          Could not reach the operations numbers just now. The page tries again every 30 seconds.
        </p>
      ) : null}

      {ops.isPending ? (
        <p className="text-sm text-muted-foreground" role="status">Loading the last 24 hours…</p>
      ) : v && !v.available ? (
        <div className="space-y-1 rounded-lg border bg-muted/40 p-4" role="status">
          <StatusPill tone="neutral">Not available</StatusPill>
          <p className="text-sm">{v.reason || "The operations numbers are not available on this deployment."}</p>
        </div>
      ) : v ? (
        <>
          <Tiles v={v} />
          <ByRoute v={v} />
          <AgentFilter agents={agents} picked={agent} onPick={pickAgent} />
          <div className={cn("grid gap-8", !agent && "lg:grid-cols-2")}>
            <Rows id="ops-slowest" title="Slowest answers" all={v.slowest} agent={agent} picked={picked?.key ?? null} onPick={setPicked} />
            <Rows id="ops-recent" title="Recent answers" all={v.recent} agent={agent} picked={picked?.key ?? null} onPick={setPicked} />
          </div>
          {picked ? (
            <PickedTrace row={picked} />
          ) : (
            <p className="text-sm text-muted-foreground">Pick an answer to see its trace: every agent, tool and model call, and when it ran.</p>
          )}
        </>
      ) : null}

      <p className="border-t pt-4 text-xs text-muted-foreground">Alerts and the full operator dashboard live in Amazon CloudWatch.</p>
    </div>
  );
}
