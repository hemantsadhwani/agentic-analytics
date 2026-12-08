import { FileText, ShieldAlert, ShieldCheck, Table2 } from "lucide-react";
import type { Summary } from "@/blocks/model";

/** The line under the answer says who wrote the words shown and what was checked (blocks.py
 *  ``Summary``). ``checked`` is the verdict on the shown words only: code-written or quoted
 *  text is never labelled "failed", even when the model's discarded sentence was. */
export function summaryLine(block: Summary): { tone: "good" | "bad" | "plain"; text: string } | null {
  const rejected = block.model_text_rejected === true;
  if (block.written_by === "code") {
    return {
      tone: "plain",
      text: rejected
        ? "Code wrote this answer from the rows; the model's wording did not pass the check."
        : "Code wrote this answer from the rows.",
    };
  }
  if (block.written_by === "quote") {
    return {
      tone: "plain",
      text: rejected
        ? "Quoted from the document as written; the model's wording did not pass the check."
        : "Quoted from the document as written.",
    };
  }
  if (block.checked === true) return { tone: "good", text: "Every number in this answer was checked against the data." };
  if (block.checked === false) return { tone: "bad", text: "The number check failed for this answer." };
  return null;
}

export function SummaryBlock({ block }: { block: Summary }) {
  const line = summaryLine(block);
  return (
    <div className="space-y-2">
      <p className="text-base leading-relaxed text-foreground">{block.text}</p>
      {line?.tone === "good" ? (
        <p className="inline-flex items-center gap-1.5 text-xs font-medium text-good">
          <ShieldCheck aria-hidden className="size-4" /> {line.text}
        </p>
      ) : line?.tone === "bad" ? (
        <p className="inline-flex items-center gap-1.5 text-xs font-medium text-bad">
          <ShieldAlert aria-hidden className="size-4" /> {line.text}
        </p>
      ) : line ? (
        <p className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
          {block.written_by === "quote" ? <FileText aria-hidden className="size-4" /> : <Table2 aria-hidden className="size-4" />}{" "}
          {line.text}
        </p>
      ) : null}
    </div>
  );
}
