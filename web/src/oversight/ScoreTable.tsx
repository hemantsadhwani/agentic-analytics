import { CircleCheck, CircleX } from "lucide-react";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@agentic/console-kit/table";
import type { Quality } from "@/api/tower";
import { utcDate } from "@/components/time";
import { agentName, percent } from "./words";

const COLUMNS = ["Agent", "Release", "Score", "Pass mark", "Result", "Measured"];

function Result({ passed }: { passed: boolean }) {
  const Icon = passed ? CircleCheck : CircleX;
  return (
    <span className={`inline-flex items-center gap-1 font-semibold ${passed ? "text-good" : "text-bad"}`}>
      <Icon aria-hidden className="size-4" />
      {passed ? "Passed" : "Below the mark"}
    </span>
  );
}

/** What the release gate measured: one line per agent and release. */
export function ScoreTable({ scores, labelledBy }: { scores: Quality["scores"]; labelledBy: string }) {
  return (
    <div className="rounded-xl border bg-card px-2">
      <Table aria-labelledby={labelledBy}>
        <TableHeader>
          <TableRow>{COLUMNS.map((name) => <TableHead key={name} scope="col">{name}</TableHead>)}</TableRow>
        </TableHeader>
        <TableBody>
          {scores.map((one) => (
            <TableRow key={one.agent + one.release}>
              <TableCell className="font-semibold">{agentName(one.agent)}</TableCell>
              <TableCell><code>{one.release}</code></TableCell>
              <TableCell className="tabular-nums">{percent(one.score)}</TableCell>
              <TableCell className="tabular-nums">{percent(one.pass_mark)}</TableCell>
              <TableCell><Result passed={one.score >= one.pass_mark} /></TableCell>
              <TableCell>{utcDate(one.measured_at)}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
