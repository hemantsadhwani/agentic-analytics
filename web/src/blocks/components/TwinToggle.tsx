import { truncatedNote } from "@/blocks/format";
import { useId, useState } from "react";
import { Table2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { DataTable } from "./DataTable";

export type Twin = { columns: string[]; rows: unknown[][]; truncated?: boolean };

/** "Show table": the chart's values as a table, one keyboard step away. */
export function TwinToggle({ twin, caption }: { twin: Twin; caption: string }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <div>
      <Button type="button" variant="outline" size="sm" aria-expanded={open} aria-controls={id} onClick={() => setOpen((o) => !o)}>
        <Table2 aria-hidden />
        {open ? "Hide table" : "Show table"}
      </Button>
      <div id={id} hidden={!open} className="mt-2">
        {open ? <DataTable columns={twin.columns} rows={twin.rows} caption={caption} /> : null}
        {open && twin.truncated ? <p className="mt-1 text-xs text-muted-foreground">{truncatedNote(twin.rows.length)}</p> : null}
      </div>
    </div>
  );
}
