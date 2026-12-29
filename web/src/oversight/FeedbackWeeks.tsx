import { formatNumber } from "@agentic/console-kit/format";
import type { Quality } from "@/api/tower";
import { utcDate } from "@/components/time";
import { SIGNALS } from "@/words";

/** How often each signal was given, week by week, in the order the service sends them. */
export function FeedbackWeeks({ counts }: { counts: Quality["feedback"] }) {
  const weeks = [...new Set(counts.map((one) => one.week))];
  return (
    <dl className="divide-y rounded-xl border bg-card px-4 text-sm">
      {weeks.map((week) => (
        <div key={week} className="grid gap-1 py-3 sm:grid-cols-[12rem_1fr]">
          <dt className="text-muted-foreground">Week of {utcDate(week)}</dt>
          <dd className="flex flex-wrap gap-x-5 gap-y-1">
            {counts.filter((one) => one.week === week).map((one) => (
              <span key={one.signal}>{SIGNALS[one.signal]}: <b className="tabular-nums">{formatNumber(one.count)}</b></span>
            ))}
          </dd>
        </div>
      ))}
    </dl>
  );
}
