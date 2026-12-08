import { ChevronRight } from "lucide-react";
import type { Working } from "@/blocks/model";
import { formatNumber, formatUsd } from "@/blocks/format";
import { ROUTE, SOURCE } from "@/blocks/labels";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";

function queryLabel(route: string, i: number, n: number) {
  if (route === "graph") return "The read-only graph query:";
  if (route === "sql" && n === 2 && i === 1) return "The second period: the same query, dates swapped by code:";
  return i === 0 ? "The read-only query:" : "Then this read-only query:";
}

/** "Show the work": how the question was read, what ran, what the checker found. Collapsed. */
export function WorkingBlock({ block }: { block: Working }) {
  const tool = block.tool as { name?: unknown; arguments?: unknown; repaired?: unknown } | null | undefined;
  const queries = block.queries ?? [];
  return (
    <Collapsible className="rounded-lg border bg-card">
      <CollapsibleTrigger className="group flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm font-semibold hover:bg-muted">
        <ChevronRight aria-hidden className="size-4 transition-transform group-data-[state=open]:rotate-90" />
        Show the work
      </CollapsibleTrigger>
      <CollapsibleContent className="space-y-3 border-t px-3 py-3 text-sm">
        <p>
          <span className="text-muted-foreground">Route: </span>
          {ROUTE[block.route] ?? block.route}
        </p>

        {block.understood?.length ? (
          <div>
            <h4 className="font-semibold">Understood as</h4>
            <ul className="mt-1 space-y-1">
              {block.understood.map((u, i) => (
                <li key={i} className="flex flex-wrap items-baseline gap-x-2">
                  {u.words ? <span className="text-muted-foreground">“{u.words}”</span> : null}
                  <b>{u.meaning}</b>
                  {u.source ? (
                    <span className="rounded border px-1.5 text-xs text-muted-foreground">{SOURCE[u.source] ?? u.source}</span>
                  ) : null}
                  {u.detail ? <span className="w-full text-xs text-muted-foreground">{u.detail}</span> : null}
                </li>
              ))}
            </ul>
          </div>
        ) : null}

        {tool && typeof tool.name === "string" ? (
          <div>
            <p>The forecast tool the model picked (code checked it{tool.repaired ? ", after one repair" : ""}):</p>
            <pre className="mt-1 overflow-x-auto rounded-md bg-code p-2 font-mono text-xs whitespace-pre-wrap">
              {tool.name + " " + JSON.stringify(tool.arguments ?? {})}
            </pre>
          </div>
        ) : null}

        {queries.map((q, i) => (
          <div key={i}>
            <p>{queryLabel(block.route, i, queries.length)}</p>
            <pre className="mt-1 overflow-x-auto rounded-md bg-code p-2 font-mono text-xs whitespace-pre-wrap">{q}</pre>
          </div>
        ))}

        {block.tables?.length ? (
          <p>
            <span className="text-muted-foreground">Tables: </span>
            <span className="font-mono text-xs">{block.tables.join(", ")}</span>
          </p>
        ) : null}

        {block.assumptions?.length ? (
          <div>
            <h4 className="font-semibold">Assumptions</h4>
            <ul className="mt-1 list-disc space-y-0.5 pl-5">
              {block.assumptions.map((a, i) => (
                <li key={i}>{a}</li>
              ))}
            </ul>
          </div>
        ) : null}

        {block.check ? (
          <p>
            {block.check.ok
              ? `Number check: ${formatNumber(block.check.numbers_checked ?? 0)} number(s), all traced to the rows.`
              : `Number check failed: ${(block.check.unsupported ?? []).join(", ")}`}
          </p>
        ) : null}
        {block.data_as_of ? <p>Data as of {block.data_as_of}.</p> : null}

        <p className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
          {block.model ? <span>Model: {block.model}</span> : null}
          {block.cost_usd !== null && block.cost_usd !== undefined ? <span>Cost: {formatUsd(block.cost_usd)}</span> : null}
          {block.latency_ms !== null && block.latency_ms !== undefined ? <span>Time: {formatNumber(block.latency_ms)} ms</span> : null}
        </p>
      </CollapsibleContent>
    </Collapsible>
  );
}
