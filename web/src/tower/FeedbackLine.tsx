// What people said about the work this week: the small line that leads to Quality.
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { formatNumber } from "@agentic/console-kit/format";
import { getQuality, towerKeys } from "@/api/tower";
import { SIGNALS, type Signal } from "@/words";

/** The signals that a person gives. The others are given by code. */
const BY_PEOPLE = new Set<Signal>(["approve", "edit", "reject", "dismiss", "thumb_up", "thumb_down"]);

/** The Monday of the week that holds `at`, as the service writes it: "2026-12-28". */
export function mondayOf(at: Date): string {
  const daysSinceMonday = (at.getUTCDay() + 6) % 7;
  const monday = Date.UTC(at.getUTCFullYear(), at.getUTCMonth(), at.getUTCDate() - daysSinceMonday);
  return new Date(monday).toISOString().slice(0, 10);
}

/** This week's counts as the service sends them, and the way to the Quality page. */
export function FeedbackLine() {
  const quality = useQuery({ queryKey: towerKeys.quality, queryFn: getQuality });
  if (!quality.data?.ok) return null;
  const monday = mondayOf(new Date());
  const counts = quality.data.body.feedback
    .filter(({ week, signal }) => week === monday && BY_PEOPLE.has(signal))
    .map(({ signal, count }) => `${SIGNALS[signal]}: ${formatNumber(count)}`);
  return (
    <p className="flex flex-wrap items-center gap-x-3 rounded-xl border bg-card px-4 py-3">
      <strong>Feedback this week</strong>
      <span className="text-ink2">{counts.join(", ") || "None yet"}</span>
      <Link to="/quality" className="ml-auto text-primary underline">What it changes: Quality</Link>
    </p>
  );
}
