import { FileText } from "lucide-react";
import type { Sources } from "@/blocks/model";

export function SourcesBlock({ block }: { block: Sources }) {
  return (
    <div>
      <h4 className="mb-1 text-sm font-semibold">Sources</h4>
      <ul className="space-y-1">
        {block.items.map((s) => (
          <li key={s.id} className="flex items-start gap-2 text-sm">
            <FileText aria-hidden className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
            <span>
              Source: {s.title} <span className="font-mono text-xs text-muted-foreground">({s.id})</span>
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
