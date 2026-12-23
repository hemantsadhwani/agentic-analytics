import { ChevronRight, CircleX } from "lucide-react";
import type { Trace, TraceSpan } from "@/blocks/model";
import { formatNumber, formatUsd } from "@agentic/console-kit/format";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@agentic/console-kit/collapsible";
import { cn } from "@agentic/console-kit/cn";

/** "850 ms" under a second, else "4.3 s". Display rounding only. */
export function formatDuration(ms: number): string {
  if (!Number.isFinite(ms)) return "";
  if (Math.abs(ms) < 1000) return `${formatNumber(Math.round(ms))} ms`;
  return `${(Math.round(ms / 100) / 10).toFixed(1)} s`;
}

/** Where a span's bar sits on the answer's timeline, in percent of the whole: left = start /
 *  total, width = duration / total, kept inside the track, never thinner than a hairline. */
export function barGeometry(startMs: number, ms: number, totalMs: number): { left: number; width: number } {
  if (!(totalMs > 0)) return { left: 0, width: 100 };
  const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
  const left = clamp((startMs / totalMs) * 100, 0, 100);
  const width = clamp((ms / totalMs) * 100, 0, 100 - left);
  return { left, width: Math.max(width, 0.5) };
}

const plural = (n: number, one: string, many: string) => `${formatNumber(n)} ${n === 1 ? one : many}`;

/** "Trace · 23 spans · 7 model calls · 4.3 s · $0.0003" (the spans left out are counted too). */
export function traceSummary(t: Trace): string {
  const spans = (t.spans?.length ?? 0) + (t.truncated ?? 0);
  return [
    "Trace",
    plural(spans, "span", "spans"),
    plural(t.model_calls ?? 0, "model call", "model calls"),
    formatDuration(t.total_ms),
    formatUsd(t.cost_usd ?? 0),
  ].join(" · ");
}

const KIND: Record<TraceSpan["kind"], { label: string; bar: string }> = {
  agent: { label: "Agent", bar: "bg-primary" },
  model: { label: "Model", bar: "bg-series-2" },
  tool: { label: "Tool", bar: "bg-series-3" },
  guardrail: { label: "Guardrail", bar: "bg-warning" },
  step: { label: "Step", bar: "bg-muted-foreground/60" },
};

function spanDetail(s: TraceSpan): string {
  const parts: string[] = [];
  if (s.kind === "model") {
    if (s.tokens_in !== null && s.tokens_in !== undefined) parts.push(`${formatNumber(s.tokens_in)} in`);
    if (s.tokens_out !== null && s.tokens_out !== undefined) parts.push(`${formatNumber(s.tokens_out)} out`);
    if (s.cost_usd !== null && s.cost_usd !== undefined) parts.push(formatUsd(s.cost_usd));
  }
  if (s.detail) parts.push(s.detail);
  return parts.join(" · ");
}

function SpanRow({ span, total }: { span: TraceSpan; total: number }) {
  const kind = KIND[span.kind] ?? KIND.step;
  const { left, width } = barGeometry(span.start_ms, span.ms, total);
  const failed = !!span.error;
  const detail = spanDetail(span);
  return (
    <tr
      data-span={span.kind}
      data-error={failed ? "true" : undefined}
      aria-label={`${span.name}, ${kind.label.toLowerCase()}, ${formatDuration(span.ms)}${failed ? `, failed: ${span.error}` : ""}`}
      className={cn("border-b last:border-0", span.kind === "agent" && "bg-wash-info/50", failed && "bg-wash-bad/60")}
    >
      <td className="py-1 pr-3 align-middle">
        <span className="flex items-center gap-1.5" style={{ paddingLeft: `${span.depth * 0.875}rem` }}>
          {failed ? <CircleX aria-hidden className="size-3.5 shrink-0 text-bad" /> : null}
          <span className={cn("font-mono text-xs break-all", span.kind === "agent" && "font-semibold text-foreground", failed && "text-bad")}>{span.name}</span>
          <span className={cn("rounded border px-1 text-[10px] leading-4 text-muted-foreground", span.kind === "agent" && "border-primary/40 text-primary")}>{kind.label}</span>
        </span>
      </td>
      <td className="py-1 pr-3 text-right align-middle text-xs whitespace-nowrap tabular-nums">{formatDuration(span.ms)}</td>
      <td className="w-[40%] min-w-32 py-1 pr-3 align-middle">
        <div className="relative h-2.5 rounded-sm bg-muted" aria-hidden>
          <div
            data-bar
            data-left={left}
            data-width={width}
            className={cn("absolute inset-y-0 rounded-sm", failed ? "bg-bad" : kind.bar)}
            style={{ left: `${left}%`, width: `${width}%` }}
          />
        </div>
        <span className="sr-only">starts at {formatDuration(span.start_ms)}</span>
      </td>
      <td className="py-1 align-middle text-xs text-muted-foreground">
        {failed ? <span className="font-semibold text-bad">Error: {span.error}</span> : null}
        {failed && detail ? " · " : null}
        {detail ? <span className="tabular-nums">{detail}</span> : null}
      </td>
    </tr>
  );
}

/** The waterfall: one row per span, depth-first in start order, indented by depth; each bar
 *  sits at its start on the answer's timeline. Agent bars that overlap ran at the same time. */
export function TraceWaterfall({ trace }: { trace: Trace }) {
  const spans = trace.spans ?? [];
  return (
    <div className="space-y-2">
      <div className="overflow-x-auto">
        <table className="w-full text-sm" aria-label="Trace waterfall">
          <thead>
            <tr className="border-b text-left text-xs text-muted-foreground">
              <th scope="col" className="py-1 pr-3 font-medium">Step</th>
              <th scope="col" className="py-1 pr-3 text-right font-medium">Time</th>
              <th scope="col" className="py-1 pr-3 font-medium">When it ran</th>
              <th scope="col" className="py-1 font-medium">Detail</th>
            </tr>
          </thead>
          <tbody>
            {spans.map((s, i) => (
              <SpanRow key={i} span={s} total={trace.total_ms} />
            ))}
          </tbody>
        </table>
      </div>
      {trace.truncated ? <p className="text-xs text-muted-foreground">{plural(trace.truncated, "more step", "more steps")} not shown.</p> : null}
      <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
        {(Object.keys(KIND) as TraceSpan["kind"][]).map((k) => (
          <span key={k} className="inline-flex items-center gap-1">
            <span aria-hidden className={cn("inline-block h-2 w-3 rounded-sm", KIND[k].bar)} />
            {KIND[k].label}
          </span>
        ))}
        <span className="inline-flex items-center gap-1">
          <span aria-hidden className="inline-block h-2 w-3 rounded-sm bg-bad" />
          Failed
        </span>
      </p>
      <p className="text-xs text-muted-foreground">
        Bars show when each step ran. Agent rows that overlap ran at the same time.{" "}
        {plural(trace.tokens_in ?? 0, "token", "tokens")} in, {plural(trace.tokens_out ?? 0, "token", "tokens")} out. Trace id{" "}
        <span className="font-mono">{trace.trace_id}</span>
      </p>
    </div>
  );
}

/** The answer's own trace (ADR-0037), collapsed by default under the answer. */
export function TraceBlock({ block, defaultOpen = false }: { block: Trace; defaultOpen?: boolean }) {
  return (
    <Collapsible className="rounded-lg border bg-card" defaultOpen={defaultOpen}>
      <CollapsibleTrigger className="group flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm font-semibold hover:bg-muted">
        <ChevronRight aria-hidden className="size-4 transition-transform group-data-[state=open]:rotate-90" />
        <span className="tabular-nums">{traceSummary(block)}</span>
      </CollapsibleTrigger>
      <CollapsibleContent className="border-t px-3 py-3">
        <TraceWaterfall trace={block} />
      </CollapsibleContent>
    </Collapsible>
  );
}
