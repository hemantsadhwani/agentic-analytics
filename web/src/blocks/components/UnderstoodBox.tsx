import type { UnderstoodLine } from "@/blocks/model";
import { SOURCE } from "@/blocks/labels";

/** "Understood as": how each word group was read, by code or by the fine-tuned reader (word, meaning, where
 *  the meaning came from). Open by default: it is the product's trust feature, as on the old page. */
export function UnderstoodBox({ lines }: { lines: UnderstoodLine[] }) {
  return (
    <section aria-label="Understood as" className="rounded-lg border bg-wash-info/60 px-3 py-2 text-sm">
      <h4 className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">Understood as</h4>
      <ul className="mt-1 space-y-1">
        {lines.map((u, i) => (
          <li key={i} className="flex flex-wrap items-baseline gap-x-2">
            {u.words ? <span className="text-muted-foreground">“{u.words}”</span> : null}
            <b>{u.meaning}</b>
            {u.source ? <span className="rounded border bg-card px-1.5 text-xs text-muted-foreground">{SOURCE[u.source] ?? u.source}</span> : null}
            {u.detail ? <span className="w-full text-xs text-muted-foreground">{u.detail}</span> : null}
          </li>
        ))}
      </ul>
    </section>
  );
}
