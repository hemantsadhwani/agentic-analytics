import type { Names, Table } from "@/blocks/model";
import { TwinToggle } from "@agentic/console-kit/twin-toggle";

/** A graph answer's names as chips, grouped under their parent when the service grouped them
 *  (provinces under their country). Real lists, so a screen reader reads them as lists; the
 *  rows stay one click away in the table. */
export function NamesBlock({ block, twin }: { block: Names; twin?: Table }) {
  const grouped = block.groups.length > 1 || !!block.groups[0]?.label;
  return (
    <figure className="space-y-3 rounded-xl border bg-card p-4">
      <figcaption className="font-semibold">{block.title}</figcaption>
      <div className={grouped ? "grid gap-3 sm:grid-cols-2 lg:grid-cols-3" : undefined}>
        {block.groups.map((g, i) => (
          <section key={g.label ?? i} aria-label={g.label ?? block.item_label} className={grouped ? "rounded-lg border bg-wash-info/40 p-3" : undefined}>
            {g.label ? (
              <h3 className="mb-2 flex items-baseline justify-between gap-2 text-sm font-semibold">
                <span>{g.label}</span>
                <span className="rounded-full bg-card px-2 text-xs font-medium tabular-nums text-muted-foreground">{g.items.length}</span>
              </h3>
            ) : null}
            <ul className="flex flex-wrap gap-1.5">
              {g.items.map((n) => (
                <li key={n} className="rounded-md border bg-card px-2 py-0.5 text-sm">
                  {n}
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
      {twin ? <TwinToggle twin={{ columns: twin.columns, rows: twin.rows, truncated: twin.truncated }} caption={`${block.title}: the rows`} /> : null}
    </figure>
  );
}
