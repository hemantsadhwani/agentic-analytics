import { truncatedNote } from "@agentic/console-kit/format";
import type { Table } from "@/blocks/model";
import { DataTable } from "@agentic/console-kit/data-table";

export function TableBlock({ block }: { block: Table }) {
  return (
    <div className="space-y-1">
      <DataTable columns={block.columns} rows={block.rows} caption="The rows as returned" />
      {block.truncated ? <p className="text-xs text-muted-foreground">{truncatedNote(block.rows.length)}</p> : null}
    </div>
  );
}
