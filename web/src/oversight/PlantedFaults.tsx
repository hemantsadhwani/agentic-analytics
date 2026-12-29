import { CircleCheck, CircleX } from "lucide-react";
import { formatNumber } from "@agentic/console-kit/format";
import type { Quality } from "@/api/tower";
import { utcDate } from "@/components/time";
import { agentName } from "@/words";

type Result = NonNullable<Quality["planted_faults"]>;

// Written before the run (docs/plans/2026-12-29-sales-control-tower.md), for 20 planted faults.
const MARKS: { name: string; mark: string; value: (result: Result) => number; reached: (value: number) => boolean }[] = [
  { name: "Faults found", mark: "at least 14 of 20", value: (r) => r.found, reached: (n) => n >= 14 },
  { name: "Faults fixed", mark: "at least 10 of 20", value: (r) => r.fixed, reached: (n) => n >= 10 },
  { name: "Bad fixes let through", mark: "at most 1", value: (r) => r.bad_fixes_let_through, reached: (n) => n <= 1 },
];

function Reached({ yes }: { yes: boolean }) {
  const Icon = yes ? CircleCheck : CircleX;
  return (
    <p className={`mt-1 inline-flex items-center gap-1 text-sm font-semibold ${yes ? "text-good" : "text-bad"}`}>
      <Icon aria-hidden className="size-4" />
      {yes ? "Mark reached" : "Mark missed"}
    </p>
  );
}

/** The proof of the improvement team: faults put in on purpose, against marks set before the run. */
export function PlantedFaults({ result, without }: { result: Result | null; /** the agents with no planted fault */ without: string[] }) {
  return (
    <div className="space-y-3">
      <p className="text-sm">
        {result
          ? `${formatNumber(result.planted)} faults were planted. The proof ran on ${utcDate(result.ran_at)}.`
          : "The planted-fault proof has not run yet."}
      </p>
      <ul aria-label="Pass marks" className="grid gap-3 sm:grid-cols-3">
        {MARKS.map(({ name, mark, value, reached }) => (
          <li key={name} className="rounded-xl border bg-card px-4 py-3.5">
            <p className="text-sm text-muted-foreground">{name}</p>
            <p className="text-2xl font-bold tabular-nums">{result ? formatNumber(value(result)) : "Not run yet"}</p>
            <p className="text-sm">Pass mark: {mark}</p>
            {result ? <Reached yes={reached(value(result))} /> : null}
          </li>
        ))}
      </ul>
      {without.length ? (
        <p className="text-sm text-muted-foreground">No fault is planted in these agents, so the proof says nothing about them: {without.map(agentName).join(", ")}.</p>
      ) : null}
    </div>
  );
}
