import { Link } from "react-router";
import { StatusPill } from "@agentic/console-kit/status-pill";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@agentic/console-kit/table";
import type { AuditRow } from "@/api/tower";
import { utcDateTime } from "@/components/time";
import { DECISIONS, reasonFor } from "@/words";

const COLUMNS = ["When", "Who", "Decision", "About", "Why"];
const address = (row: AuditRow) => `/${row.about === "case" ? "cases" : "reports"}/${encodeURIComponent(row.id)}`;

function Row({ row }: { row: AuditRow }) {
  const { text, tone } = DECISIONS[row.decision];
  return (
    <TableRow>
      <TableCell className="text-muted-foreground tabular-nums">
        <time dateTime={row.at}>{utcDateTime(row.at)}</time>
      </TableCell>
      <TableCell className="font-semibold">{row.who}</TableCell>
      <TableCell><StatusPill tone={tone}>{text}</StatusPill></TableCell>
      <TableCell className="min-w-64 whitespace-normal">
        <Link to={address(row)} className="text-primary underline underline-offset-2">{row.title}</Link>
        <span className="text-muted-foreground"> ({row.about})</span>
      </TableCell>
      <TableCell className="min-w-40 whitespace-normal">{reasonFor(row)}</TableCell>
    </TableRow>
  );
}

/** Every decision, newest first: when, who, what, about which case or report, and why. */
export function AuditTable({ rows, labelledBy }: { rows: AuditRow[]; labelledBy: string }) {
  return (
    <div className="rounded-xl border bg-card px-2">
      <Table aria-labelledby={labelledBy}>
        <TableHeader>
          <TableRow>{COLUMNS.map((name) => <TableHead key={name} scope="col">{name}</TableHead>)}</TableRow>
        </TableHeader>
        <TableBody>{rows.map((row) => <Row key={row.at + row.id + row.decision} row={row} />)}</TableBody>
      </Table>
    </div>
  );
}
