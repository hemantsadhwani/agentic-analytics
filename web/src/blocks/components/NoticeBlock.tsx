import { Ban, CircleAlert, Gauge, PlugZap } from "lucide-react";
import type { Notice } from "@/blocks/model";
import { cn } from "@agentic/console-kit/cn";

const KIND = {
  refused: { label: "Refused", Icon: Ban, cls: "border-bad/40 bg-wash-bad" },
  unavailable: { label: "Unavailable", Icon: PlugZap, cls: "border-border bg-muted" },
  limit: { label: "Limit reached", Icon: Gauge, cls: "border-warning/40 bg-wash-warn" },
  error: { label: "Error", Icon: CircleAlert, cls: "border-bad/40 bg-wash-bad" },
} as const;

/** No answer, said plainly: an icon, a word and the service's sentence. */
export function NoticeBlock({ block }: { block: Notice }) {
  const k = KIND[block.kind] ?? KIND.error;
  return (
    <div className={cn("flex gap-3 rounded-lg border p-3", k.cls)}>
      <k.Icon aria-hidden className="mt-0.5 size-5 shrink-0" />
      <div>
        <p className="text-sm font-semibold">{k.label}</p>
        <p className="text-sm">{block.text}</p>
      </div>
    </div>
  );
}
