import { ArrowDownRight, ArrowUpRight, Minus } from "lucide-react";
import type { Tile } from "@/blocks/model";
import { direction, formatNumber, formatPct, formatSigned } from "@/blocks/format";
import { cn } from "@/lib/utils";

/** One number and, when the question compared two periods, the earlier value and the change,
 *  all as sent. Direction is shown with an arrow, a sign and a word, never by colour alone. */
export function TileBlock({ block }: { block: Tile }) {
  const dir = direction(block.change ?? block.change_pct);
  const Arrow = dir === "up" ? ArrowUpRight : dir === "down" ? ArrowDownRight : Minus;
  return (
    <div className="rounded-xl border bg-card p-4">
      <p className="text-sm font-medium text-muted-foreground">{block.label}</p>
      <p className="mt-1 text-3xl font-bold tracking-tight tabular-nums">{formatNumber(block.value)}</p>
      {block.measure ? <p className="text-sm text-muted-foreground">{block.measure}</p> : null}
      {block.earlier !== null && block.earlier !== undefined ? (
        <dl className="mt-3 grid gap-x-6 gap-y-1 text-sm sm:grid-cols-[auto_1fr]">
          <dt className="text-muted-foreground">Earlier period</dt>
          <dd className="tabular-nums">{formatNumber(block.earlier)}</dd>
          {block.change !== null && block.change !== undefined ? (
            <>
              <dt className="text-muted-foreground">Change</dt>
              <dd className={cn("inline-flex items-center gap-1 tabular-nums font-semibold", dir === "up" && "text-good", dir === "down" && "text-bad")}>
                <Arrow aria-hidden className="size-4" />
                <span>
                  {dir === "up" ? "Up " : dir === "down" ? "Down " : ""}
                  {formatSigned(block.change)}
                  {block.change_pct !== null && block.change_pct !== undefined ? ` (${formatPct(block.change_pct)})` : ""}
                </span>
              </dd>
            </>
          ) : block.change_pct !== null && block.change_pct !== undefined ? (
            <>
              <dt className="text-muted-foreground">Change</dt>
              <dd className="tabular-nums font-semibold">{formatPct(block.change_pct)}</dd>
            </>
          ) : null}
        </dl>
      ) : null}
      {block.note ? <p className="mt-2 text-xs text-muted-foreground">{block.note}</p> : null}
    </div>
  );
}
