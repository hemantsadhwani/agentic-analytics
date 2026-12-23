import { ArrowDownRight, ArrowUpRight, Minus } from "lucide-react";
import type { Tile } from "@/blocks/model";
import { direction, formatCompact, formatNumber, formatPct, formatSigned } from "@agentic/console-kit/format";
import { cn } from "@agentic/console-kit/cn";

/** The unit the governed measure's label names: "Total sales (USD)" → $, "Gross margin
 *  (% of sales)" → %. Only a label is read; no number is changed. */
function unitOf(measure: string | null | undefined): "usd" | "pct" | null {
  if (!measure) return null;
  if (/\(%|percent|% of/i.test(measure)) return "pct";
  if (/\(USD\)|\$/.test(measure)) return "usd";
  return null;
}

function withUnit(text: string, unit: "usd" | "pct" | null): string {
  if (unit === "pct") return `${text}%`;
  if (unit === "usd") return /^[-+−]/.test(text) ? `${text[0]}$${text.slice(1)}` : `$${text}`;
  return text;
}

/** A big value in short form (49.9M) with every digit beneath it when the two differ. */
function Big({ value, unit, size = "text-5xl" }: { value: Tile["value"]; unit: "usd" | "pct" | null; size?: string }) {
  if (typeof value !== "number") return <p className={cn(size, "font-bold tracking-tight")}>{String(value)}</p>;
  const short = withUnit(formatCompact(value), unit);
  const full = withUnit(formatNumber(value), unit);
  return (
    <div>
      <p className={cn(size, "font-bold tracking-tight tabular-nums")} title={full}>{short}</p>
      {short !== full ? <p className="mt-1 text-sm tabular-nums text-muted-foreground">{full}</p> : null}
    </div>
  );
}

/** One number and, when the question compared two periods, the earlier value and the change,
 *  all as sent. Direction is shown with an arrow, a sign and a word, never by colour alone. */
export function TileBlock({ block }: { block: Tile }) {
  const unit = unitOf(block.measure);
  const hasEarlier = block.earlier !== null && block.earlier !== undefined;
  const dir = direction(block.change ?? block.change_pct);
  const Arrow = dir === "up" ? ArrowUpRight : dir === "down" ? ArrowDownRight : Minus;
  const tone = dir === "up" ? "text-good" : dir === "down" ? "text-bad" : "";
  const [now, before] = (block.note ?? "").split(" vs ");

  if (!hasEarlier) {
    return (
      <div className="rounded-2xl border bg-gradient-to-br from-card to-wash-info/40 p-6">
        <p className="text-sm font-semibold uppercase tracking-wide text-muted-foreground">{block.label}</p>
        <div className="mt-2">
          <Big value={block.value} unit={unit} />
        </div>
        <div className="mt-3 flex flex-wrap gap-x-3 gap-y-1 text-sm text-muted-foreground">
          {block.measure && block.measure !== block.label ? <span className="font-medium text-ink2">{block.measure}</span> : null}
          {block.note ? <span>{block.note}</span> : null}
        </div>
      </div>
    );
  }

  // Two periods: this period, the earlier one and the change, then a pair of bars drawn
  // from the two values sent (bar lengths only; no number is derived for display).
  const a = typeof block.value === "number" ? Math.abs(block.value) : 0;
  const b = typeof block.earlier === "number" ? Math.abs(block.earlier) : 0;
  const top = Math.max(a, b) || 1;
  return (
    <div className="space-y-4 rounded-2xl border bg-card p-6">
      <p className="text-sm font-semibold uppercase tracking-wide text-muted-foreground">
        {block.label}
        {block.measure ? <span className="font-normal normal-case"> · {block.measure}</span> : null}
      </p>
      <div className="grid gap-4 sm:grid-cols-3">
        <div className="rounded-xl bg-wash-info/50 p-4">
          <p className="text-xs font-medium text-muted-foreground">{now || "This period"}</p>
          <Big value={block.value} unit={unit} size="text-3xl" />
        </div>
        <div className="rounded-xl bg-muted/50 p-4">
          <p className="text-xs font-medium text-muted-foreground">{before || "Earlier period"}</p>
          <Big value={block.earlier as number} unit={unit} size="text-3xl" />
        </div>
        <div className="rounded-xl border p-4">
          <p className="text-xs font-medium text-muted-foreground">Change</p>
          {block.change_pct !== null && block.change_pct !== undefined ? (
            <p className={cn("inline-flex items-center gap-1 text-3xl font-bold tracking-tight tabular-nums", tone)}>
              <Arrow aria-hidden className="size-6" />
              {formatPct(block.change_pct)}
            </p>
          ) : null}
          {block.change !== null && block.change !== undefined ? (
            <p className={cn("mt-1 text-sm font-semibold tabular-nums", tone)}>
              {`${dir === "up" ? "Up " : dir === "down" ? "Down " : ""}${withUnit(formatSigned(block.change), unit === "pct" ? null : unit)}${unit === "pct" ? " points" : ""}`}
            </p>
          ) : null}
        </div>
      </div>
      <div aria-hidden className="space-y-2">
        {[
          { name: now || "This period", v: a, cls: "bg-[var(--series-1)]" },
          { name: before || "Earlier period", v: b, cls: "bg-[var(--series-1)]/40" },
        ].map((r) => (
          <div key={r.name} className="grid grid-cols-[minmax(0,14rem)_1fr] items-center gap-3 text-xs text-muted-foreground">
            <span className="truncate">{r.name}</span>
            <span className="h-3 rounded-r-md">
              <span className={cn("block h-3 rounded-r-md", r.cls)} style={{ width: `${(r.v / top) * 100}%` }} />
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}
