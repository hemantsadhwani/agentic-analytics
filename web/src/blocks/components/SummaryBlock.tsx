import { ShieldCheck, ShieldAlert } from "lucide-react";
import type { Summary } from "@/blocks/model";

export function SummaryBlock({ block }: { block: Summary }) {
  return (
    <div className="space-y-2">
      <p className="text-base leading-relaxed text-foreground">{block.text}</p>
      {block.checked === true ? (
        <p className="inline-flex items-center gap-1.5 text-xs font-medium text-good">
          <ShieldCheck aria-hidden className="size-4" /> Every number in this answer was checked against the data.
        </p>
      ) : block.checked === false ? (
        <p className="inline-flex items-center gap-1.5 text-xs font-medium text-bad">
          <ShieldAlert aria-hidden className="size-4" /> The number check failed for this answer.
        </p>
      ) : null}
    </div>
  );
}
