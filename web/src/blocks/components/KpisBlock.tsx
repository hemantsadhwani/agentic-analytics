import { ArrowDownRight, ArrowUpRight, Calculator } from "lucide-react";
import type { Kpis } from "@/blocks/model";
import { formatCompact, formatNumber, formatPct } from "@agentic/console-kit/format";
import { cn } from "@agentic/console-kit/cn";

/** The headline figures above a chart: total, top item, latest period and its change. Code
 *  computed them from the rows (blocks.py ``Kpis``); the card says so. Values show in the
 *  short form (102.3M); hovering shows every digit. Direction is an arrow and a sign, never
 *  colour alone. */
export function KpisBlock({ block }: { block: Kpis }) {
  const cols = block.items.length >= 4 ? "sm:grid-cols-2 lg:grid-cols-4" : block.items.length === 3 ? "sm:grid-cols-3" : "sm:grid-cols-2";
  return (
    <section aria-label="Headline figures" className="space-y-1.5">
      <div className={cn("grid gap-3", cols)}>
        {block.items.map((k, i) => {
          const num = typeof k.value === "number";
          const pct = k.change_pct;
          const up = pct !== null && pct !== undefined && pct > 0;
          const down = pct !== null && pct !== undefined && pct < 0;
          return (
            <div key={i} className="rounded-xl border bg-card px-4 py-3.5">
              <p className="truncate text-[26px] leading-tight font-bold tracking-tight tabular-nums" title={num ? formatNumber(k.value) : String(k.value)}>
                {num ? formatCompact(k.value) : String(k.value)}
              </p>
              <p className="mt-1 flex flex-wrap items-center gap-x-2 text-sm text-muted-foreground">
                <span className="truncate">{k.label}</span>
                {pct !== null && pct !== undefined ? (
                  <span className={cn("inline-flex items-center gap-0.5 font-semibold tabular-nums", up && "text-good", down && "text-bad")}>
                    {up ? <ArrowUpRight aria-hidden className="size-3.5" /> : down ? <ArrowDownRight aria-hidden className="size-3.5" /> : null}
                    {formatPct(pct)}
                  </span>
                ) : null}
              </p>
              {k.note ? <p className="mt-0.5 truncate text-xs text-muted-foreground">{k.note}</p> : null}
            </div>
          );
        })}
      </div>
      <p className="inline-flex items-center gap-1 text-[11px] text-muted-foreground">
        <Calculator aria-hidden className="size-3" />
        {block.basis}
        {block.measure ? ` · ${block.measure}` : ""}
      </p>
    </section>
  );
}
