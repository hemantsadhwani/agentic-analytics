import { useContext, useId } from "react";
import { CircleSlash, Info, ShieldCheck } from "lucide-react";
import type { Finding } from "@/blocks/model";
import { AGENT } from "@/blocks/labels";
import { FindingExtra } from "@/blocks/findingExtra";
import { SourcesBlock } from "./SourcesBlock";
import { TwinToggle } from "@agentic/console-kit/twin-toggle";

/** The check mark, or the quiet note: what the code checker said about this finding's numbers
 *  (blocks.py ``Finding.checked``, against the finding's own rows). */
export function findingMark(f: Finding): { tone: "good" | "plain"; text: string } | null {
  if (f.status === "failed") return { tone: "plain", text: f.note ? `No finding: ${f.note}.` : "No finding: this agent did not finish." };
  if (f.status === "unchecked" || f.checked === false)
    return { tone: "plain", text: "Could not be checked against its rows, so its numbers are not used in the answer." };
  if (f.status === "nothing") return { tone: "plain", text: "Nothing found for this question." };
  if (f.checked === true) return { tone: "good", text: "Checked by code against its rows" };
  // the knowledge graph's answer is a list of names: no number to check against rows
  if (f.agent === "relationships" && f.status === "ok") return { tone: "plain", text: "Names only: no numbers to check." };
  return null;
}

/** What one agent found: the lines code wrote from the rows, the rows behind them, the
 *  documents cited, and whether the checker passed it. No model wrote these lines. */
export function FindingBlock({ block }: { block: Finding }) {
  const id = useId();
  const mark = findingMark(block);
  const lines = block.lines ?? [];
  const sources = block.sources ?? [];
  const quiet = block.status !== "ok";
  const extra = useContext(FindingExtra);
  return (
    <article aria-labelledby={id} tabIndex={-1} className="scroll-mt-24 space-y-2 rounded-xl border bg-card p-4" data-finding={block.task_id}>
      <header className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
        <h3 id={id} className="text-base font-semibold">
          {block.title}
        </h3>
        <span className="text-xs text-muted-foreground">
          {block.agent_label || AGENT[block.agent] || block.agent} · {block.task_id}
        </span>
      </header>
      {lines.length ? (
        <ul className={quiet ? "space-y-1 text-sm text-muted-foreground" : "space-y-1 text-sm"}>
          {lines.map((l, i) => (
            <li key={i} className="flex gap-2">
              <span aria-hidden className="mt-2 size-1.5 shrink-0 rounded-full bg-muted-foreground/60" />
              <span>{l}</span>
            </li>
          ))}
        </ul>
      ) : null}
      {block.table && block.table.columns.length ? (
        <TwinToggle
          twin={{ columns: block.table.columns, rows: block.table.rows, truncated: block.table.truncated }}
          caption={`${block.title}: the rows behind these lines`}
        />
      ) : null}
      {sources.length ? <SourcesBlock block={{ type: "sources", items: sources }} /> : null}
      {block.note && block.status === "ok" ? <p className="text-xs text-muted-foreground">{block.note}</p> : null}
      {mark?.tone === "good" ? (
        <p className="inline-flex items-center gap-1.5 text-xs font-medium text-good">
          <ShieldCheck aria-hidden className="size-4" /> {mark.text}
        </p>
      ) : mark ? (
        <p className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
          {block.status === "nothing" || (block.agent === "relationships" && block.status === "ok") ? <Info aria-hidden className="size-4" /> : <CircleSlash aria-hidden className="size-4" />} {mark.text}
        </p>
      ) : null}
      {extra ? extra(block) : null}
    </article>
  );
}
