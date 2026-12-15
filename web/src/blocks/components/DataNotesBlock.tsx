import { CalendarX2 } from "lucide-react";
import type { DataNotes } from "@/blocks/model";

/** The completeness verdict, written by code from the data's own dates: shown before anything
 *  the agents found, because a period the data does not fully cover changes how every finding
 *  below it reads. */
export function DataNotesBlock({ block }: { block: DataNotes }) {
  return (
    <section aria-label="Data note" className="flex gap-3 rounded-lg border border-warning/40 bg-wash-warn p-3" role="note">
      <CalendarX2 aria-hidden className="mt-0.5 size-5 shrink-0 text-warning" />
      <div className="space-y-1">
        <p className="text-sm font-semibold">Data note: read the findings with this in mind</p>
        <ul className="space-y-0.5 text-sm">
          {block.items.map((n, i) => (
            <li key={i} className="first-letter:uppercase">
              {n}
            </li>
          ))}
        </ul>
        <p className="text-[11px] text-muted-foreground">{block.basis}</p>
      </div>
    </section>
  );
}
