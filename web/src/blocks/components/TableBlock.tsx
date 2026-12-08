import type { Table } from "@/blocks/model";
import { DataTable } from "./DataTable";

export function TableBlock({ block }: { block: Table }) {
  return (
    <div className="space-y-1">
      <DataTable columns={block.columns} rows={block.rows} caption="The rows as returned" />
      {block.truncated ? <p className="text-xs text-muted-foreground">Only the first rows were sent; the result has more.</p> : null}
    </div>
  );
}
