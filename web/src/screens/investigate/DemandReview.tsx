// The demand-planning agent's panel, under the Forecast check's finding (ADR-0036). Another
// team's agent, deployed separately: the sales assistant asks it over A2A to review a forecast
// that missed its band, and this panel shows that agent's task as it moves. The agent ends a
// review in one of two ways, by its own rule: a verdict that proposes no model change (keep,
// watch) it completes itself, with no sign-off; a verdict that proposes one (re_evaluate) waits
// for a demand planner, who approves or declines it. A signed-in person may run a review again;
// a waiting review it replaces is canceled by the agent, with the agent's sentence saying so.
// Every value comes from the service's ReviewView (built by code); the agent's own words (its
// status line and its note) are shown labelled as its words, as plain text (React escapes them).
import { useContext, useId, useState } from "react";
import { Ban, Check, CircleDashed, CircleX, ExternalLink, Loader2, RotateCw, type LucideIcon } from "lucide-react";
import type { ReviewView, VerdictView } from "@/api/reviews";
import { AuthContext } from "@/auth/AuthProvider";
import type { Finding } from "@/blocks/model";
import { formatNumber } from "@agentic/console-kit/format";
import type { Tone } from "@agentic/console-kit/status-pill";
import { StatusPill } from "@agentic/console-kit/status-pill";
import { Button } from "@agentic/console-kit/button";
import { cn } from "@agentic/console-kit/cn";
import { useDemandReview } from "./useDemandReview";

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

/** "2013-06" -> "June 2013" (shown as sent when it is not a month). */
export function monthLabel(period: string): string {
  const m = /^(\d{4})-(\d{2})$/.exec(period);
  const name = m ? MONTHS[Number(m[2]) - 1] : undefined;
  return m && name ? `${name} ${m[1]}` : period;
}

/** "2026-12-17T10:02:00Z" -> "17 Dec 2026", in UTC (the time the agent recorded). */
export function dayLabel(iso: string): string {
  const t = new Date(iso);
  if (Number.isNaN(t.getTime())) return iso;
  return `${t.getUTCDate()} ${MONTHS[t.getUTCMonth()]!.slice(0, 3)} ${t.getUTCFullYear()}`;
}

/** A long id, shortened for the footer: the first 8 characters. */
const short = (id: string) => (id.length > 8 ? id.slice(0, 8) : id);
// Percent columns: always one decimal, so 23 reads "23.0" beside "19.1".
const pct1 = (n: number) => n.toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 });

export const VERDICT_WORDS: Record<VerdictView["verdict"], { text: string; tone: Tone }> = {
  keep: { text: "Keep the champion", tone: "good" },
  watch: { text: "Watch this series", tone: "warn" },
  re_evaluate: { text: "Raise at the next model review", tone: "bad" },
};

const SIGN_BLOCK: Record<string, string> = {
  sign_in: "Sign in as a demand planner to sign this review.",
  not_a_planner: "Only a demand planner can sign this review.",
  four_eyes: "You asked for this review. Another person must sign it.",
};

// --- the three-step strip ------------------------------------------------------------------------

type StepState = "done" | "now" | "next";
const AT: Partial<Record<ReviewView["state"], number>> = { submitted: 0, working: 1, input_required: 2, completed: 3 };

/** The third step is named by what is known: how the review ended, or that it waits. */
function lastStep(review: ReviewView): string {
  if (review.state === "completed") return review.sign_off ? "Signed off" : "Completed by the agent";
  if (review.state === "input_required") return "Waiting for a demand planner";
  return "Verdict";
}

const STEP_WORD: Record<StepState, string> = { done: "Done", now: "Now", next: "Not yet" };
const STEP_TONE: Record<StepState, Tone> = { done: "good", now: "busy", next: "neutral" };
const STEP_ICON: Record<StepState, LucideIcon> = { done: Check, now: Loader2, next: CircleDashed };
const STEP_CLS: Record<StepState, string> = {
  done: "border-good/50 bg-card",
  now: "border-primary bg-wash-info ring-2 ring-primary/30",
  next: "border-dashed bg-card",
};
const LINE_CLS: Record<StepState, string> = { done: "bg-good", now: "bg-primary", next: "bg-border" };

function Strip({ review }: { review: ReviewView }) {
  const at = AT[review.state] ?? 0;
  const steps = ["Submitted", "Working", lastStep(review)];
  return (
    <ol aria-label="The agent's task, step by step" className="grid gap-3 sm:grid-cols-3 sm:gap-6" data-testid="review-strip">
      {steps.map((name, i) => {
        const st: StepState = i < at ? "done" : i === at ? "now" : "next";
        const Icon = STEP_ICON[st];
        const waitingNow = st === "now" && i === 2;
        return (
          <li key={i} className="relative" data-step={name} data-state={st}>
            {i > 0 ? (
              <>
                <span aria-hidden className={cn("absolute top-1/2 -left-6 hidden h-0.5 w-6 sm:block", LINE_CLS[st])} />
                <span aria-hidden className={cn("absolute -top-3 left-6 h-3 w-0.5 sm:hidden", LINE_CLS[st])} />
              </>
            ) : null}
            <div className={cn("flex h-full flex-col gap-1 rounded-xl border p-3 transition-colors motion-reduce:transition-none", STEP_CLS[st])}>
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <span className="text-sm font-semibold">{name}</span>
                <StatusPill tone={waitingNow ? "warn" : STEP_TONE[st]} className="ml-auto gap-1">
                  <Icon aria-hidden className={cn("size-3", st === "now" && !waitingNow && "animate-spin motion-reduce:animate-none")} />
                  {waitingNow ? "Waiting" : STEP_WORD[st]}
                </StatusPill>
              </div>
              {i === 1 && st === "now" && review.status_text ? (
                <p className="text-xs text-ink2">
                  <span className="sr-only">The agent says: </span>
                  {review.status_text}
                </p>
              ) : null}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

// --- the verdict ------------------------------------------------------------------------------

function Verdict({ v, period }: { v: VerdictView; period: string }) {
  const words = VERDICT_WORDS[v.verdict];
  const rows = [...v.models].sort((a, b) => Number(b.is_champion) - Number(a.is_champion));
  const capId = useId();
  return (
    <div className="space-y-3" data-testid="review-verdict">
      <p className="flex flex-wrap items-center gap-2 text-sm">
        <span className="font-semibold">The agent's verdict:</span>
        <StatusPill tone={words.tone}>{words.text}</StatusPill>
      </p>
      {v.reasons.length ? (
        <ul aria-label="Why, written by the agent's code" className="space-y-1 text-sm">
          {v.reasons.map((r, i) => (
            <li key={i} className="flex gap-2">
              <span aria-hidden className="mt-2 size-1.5 shrink-0 rounded-full bg-muted-foreground/60" />
              <span>{r}</span>
            </li>
          ))}
        </ul>
      ) : null}
      <div className="overflow-x-auto">
        <table className="w-full min-w-[34rem] text-left text-xs tabular-nums" aria-describedby={capId}>
          <caption id={capId} className="mb-1 text-left text-xs text-muted-foreground">
            Every model the agent re-tested on {v.series_id}: its error over the backtest, and its forecast for {monthLabel(period)} (actual {formatNumber(v.record.actual)}).
            {" "}The champion's row is a fresh re-run. The agent gives a verdict only if it agrees with its stored forecast ({formatNumber(v.record.forecast_p50)}).
          </caption>
          <thead className="border-b text-muted-foreground">
            <tr>
              <th scope="col" className="py-1 pr-3 font-medium">Model</th>
              <th scope="col" className="py-1 pr-3 font-medium">Champion</th>
              <th scope="col" className="py-1 pr-3 text-right font-medium">WAPE %</th>
              <th scope="col" className="py-1 pr-3 text-right font-medium">Bias %</th>
              <th scope="col" className="py-1 pr-3 text-right font-medium">Forecast for {monthLabel(period)}</th>
              <th scope="col" className="py-1 text-right font-medium">Error %</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((m) => (
              <tr key={m.model_name} className={cn("border-b border-grid", m.is_champion && "font-semibold")} data-model={m.model_name}>
                <th scope="row" className="py-1 pr-3 font-mono font-normal">
                  {m.model_name}
                  {m.is_baseline ? <span className="ml-1 text-muted-foreground">(baseline)</span> : null}
                </th>
                <td className="py-1 pr-3">{m.is_champion ? <span className="inline-flex items-center gap-1"><Check aria-hidden className="size-3.5 text-good" />Champion</span> : ""}</td>
                <td className="py-1 pr-3 text-right">{pct1(m.wape_pct)}</td>
                <td className="py-1 pr-3 text-right">{pct1(m.bias_pct)}</td>
                <td className="py-1 pr-3 text-right">{formatNumber(m.forecast)}</td>
                <td className="py-1 text-right">{pct1(m.error_pct)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <figure className="space-y-1 rounded-lg border-l-4 border-series-3 bg-muted/60 p-3" data-testid="review-note">
        <figcaption className="text-xs font-semibold">The agent's note</figcaption>
        <blockquote className="text-sm">{v.note}</blockquote>
        <p className="text-[11px] text-muted-foreground">
          {v.note_source === "code" ? "Written by the agent's code." : "Written by the agent's model; its numbers are checked by the agent's code."}
        </p>
      </figure>
    </div>
  );
}

// --- how the review ends: by the agent, or by a demand planner ----------------------------------

/** The agent's own closing sentence (its status line), labelled as its words. */
function AgentSays({ text }: { text: string }) {
  return text ? (
    <p className="text-sm text-ink2" data-testid="review-agent-says">
      <span className="sr-only">The agent says: </span>
      {text}
    </p>
  ) : null;
}

function SignOff({ review, onDecide, busy }: { review: ReviewView; onDecide: (d: "approve" | "decline", comment: string) => void; busy: boolean }) {
  const [comment, setComment] = useState("");
  const id = useId();
  if (review.state === "completed" && !review.sign_off) {
    return (
      <div className="space-y-1 text-sm" data-testid="review-closing">
        <p className="flex items-center gap-1.5 font-medium">
          <Check aria-hidden className="size-4 text-good" />
          Completed by the agent. No sign-off was asked for.
        </p>
        <AgentSays text={review.status_text} />
      </div>
    );
  }
  if (review.state === "completed" && review.sign_off) {
    const so = review.sign_off;
    return (
      <div className="space-y-1 text-sm" data-testid="review-signoff">
        <p className="flex items-center gap-1.5 font-medium">
          {so.decision === "approve" ? <Check aria-hidden className="size-4 text-good" /> : <CircleX aria-hidden className="size-4 text-bad" />}
          {so.decision === "approve" ? "Approved" : "Declined"} by a demand planner on {dayLabel(so.at)}
          {so.by_you ? " (you)" : ""}
        </p>
        {so.comment ? <p className="text-ink2">“{so.comment}”</p> : null}
      </div>
    );
  }
  if (review.state !== "input_required") return null;
  if (!review.can_sign) {
    const why = SIGN_BLOCK[review.sign_block];
    return (
      <>
        <AgentSays text={review.status_text} />
        {why ? <p className="text-sm text-muted-foreground" data-testid="review-signoff">{why}</p> : null}
      </>
    );
  }
  return (
    <>
      <AgentSays text={review.status_text} />
      <form
        className="space-y-2"
        data-testid="review-signoff"
        onSubmit={(e) => e.preventDefault()}
      >
        <label htmlFor={id} className="block text-sm font-medium">
          Your comment (optional)
        </label>
        <textarea
          id={id}
          maxLength={300}
          rows={2}
          value={comment}
          onChange={(e) => setComment(e.target.value)}
          className="w-full rounded-md border bg-background p-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
        />
        <div className="flex flex-wrap gap-2">
          <Button type="button" size="sm" disabled={busy} onClick={() => onDecide("approve", comment)}>
            <Check aria-hidden />
            Approve
          </Button>
          <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => onDecide("decline", comment)}>
            <Ban aria-hidden />
            Decline
          </Button>
        </div>
      </form>
    </>
  );
}

// --- the panel ---------------------------------------------------------------------------------

const FINISHED_BAD = new Set(["rejected", "failed", "canceled"]);
// "Run again" is offered for these; a refusal (rejected) would only be refused again.
const CAN_RUN_AGAIN = new Set(["completed", "input_required", "failed", "canceled"]);

function summary(review: ReviewView): string {
  if (review.state === "input_required") return "waiting for a demand planner";
  if (review.state === "completed") return review.sign_off ? "signed off" : "completed by the agent";
  return review.state;
}

/** One review panel: one series, one month. Draws nothing until the service says the feature
 *  is available (and nothing at all when it is not). */
export function DemandReview({ seriesId, period }: { seriesId: string; period: string }) {
  const auth = useContext(AuthContext);
  const signedIn = auth?.status === "in" && !!auth.token;
  const r = useDemandReview(seriesId, period, signedIn);
  const headingId = useId();
  if (r.available !== true) return null;
  const review = r.review;
  const month = monthLabel(period);
  const cardUrl = review?.agent.card_url;

  return (
    <section aria-labelledby={headingId} className="space-y-3 rounded-xl border border-l-4 border-l-series-3 bg-card p-4" data-testid="demand-review" data-state={review?.state ?? "none"}>
      <header className="space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <h4 id={headingId} className="text-base font-semibold">
            Demand-planning agent
          </h4>
          <span className="rounded-full border border-primary/30 bg-accent px-1.5 text-[11px] leading-5 font-medium text-accent-foreground">A2A</span>
          {cardUrl ? (
            <a href={cardUrl} target="_blank" rel="noopener noreferrer" className="ml-auto inline-flex items-center gap-1 text-xs font-medium text-primary underline underline-offset-4">
              agent card
              <ExternalLink aria-hidden className="size-3" />
              <span className="sr-only">(opens in a new tab)</span>
            </a>
          ) : null}
        </div>
        <p className="text-sm text-ink2">Another team's agent, deployed separately. The sales assistant asks; this agent decides.</p>
      </header>

      <div aria-live="polite" className="space-y-3">
        {!review ? (
          <div className="flex flex-wrap items-center gap-3">
            <p className="text-sm">
              {month} was outside the forecast band. This agent can re-test its models for this series.
            </p>
            {signedIn ? (
              <Button type="button" size="sm" disabled={r.busy} onClick={() => void r.ask()}>
                {r.busy ? <Loader2 aria-hidden className="animate-spin motion-reduce:animate-none" /> : null}
                Ask for a review
              </Button>
            ) : auth && auth.status === "out" ? (
              <Button type="button" size="sm" variant="outline" onClick={() => auth.signIn(auth.google ? "Google" : undefined)}>
                Sign in to ask for a review
              </Button>
            ) : null}
          </div>
        ) : review.state === "unknown" ? (
          <p className="text-sm text-muted-foreground" data-testid="review-ended">
            The agent reports a state this page does not know.
          </p>
        ) : FINISHED_BAD.has(review.state) ? (
          <p className="flex items-start gap-2 rounded-lg border border-warning/40 bg-wash-warn p-3 text-sm" data-testid="review-ended">
            <CircleX aria-hidden className="mt-0.5 size-4 shrink-0 text-warning" />
            {review.refusal?.message ? (
              <span>{review.refusal.message}</span>
            ) : review.status_text ? (
              <span className="text-ink2">
                <span className="sr-only">The agent says: </span>
                {review.status_text}
              </span>
            ) : (
              <span>The agent could not finish this review.</span>
            )}
          </p>
        ) : (
          <>
            <p className="sr-only">
              Review of {month}: {summary(review)}.
            </p>
            <Strip review={review} />
          </>
        )}

        {review?.not_understood ? (
          <p className="text-sm text-muted-foreground" data-testid="review-not-understood">
            The agent sent a part this page does not understand, so it is not shown.
          </p>
        ) : null}
        {review?.verdict ? <Verdict v={review.verdict} period={period} /> : null}
        {review ? <SignOff key={review.id} review={review} busy={r.busy} onDecide={(d, c) => void r.decide(d, c)} /> : null}
        {signedIn && review && CAN_RUN_AGAIN.has(review.state) ? (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <Button type="button" size="sm" variant="outline" disabled={r.busy} onClick={() => void r.again()} data-testid="review-again">
              <RotateCw aria-hidden />
              Run again
            </Button>
            <p className="text-xs text-muted-foreground">
              {review.state === "input_required" ? "A new run replaces this waiting review." : "The agent re-tests its models again; the earlier review stays in its records."}
            </p>
          </div>
        ) : null}
        {r.error ? (
          <p role="status" className="text-sm text-muted-foreground" data-testid="review-error">
            {r.error}
          </p>
        ) : null}
        {r.stopped ? (
          <p className="text-sm text-muted-foreground">
            Stopped checking after five minutes.{" "}
            <button type="button" onClick={r.refresh} className="font-medium text-primary underline underline-offset-4">
              Refresh
            </button>
          </p>
        ) : null}
      </div>

      {review ? (
        <p className="border-t border-grid pt-2 text-[11px] text-muted-foreground" data-testid="review-footer">
          Reached over A2A 1.0 (HTTP+JSON), OAuth2 client credentials · task <span className="font-mono">{short(review.id)}</span> · trace{" "}
          <span className="font-mono">{short(review.trace_id)}</span>
        </p>
      ) : null}
    </section>
  );
}

/** The panels under one forecast finding: one per month outside the band, at most three. */
export function DemandReviews({ finding }: { finding: Finding }) {
  const t = finding.agent === "forecast" ? finding.review_target : null;
  if (!t) return null;
  return (
    <div className="space-y-3 border-t border-grid pt-3">
      {t.periods.slice(0, 3).map((p) => (
        <DemandReview key={`${t.series_id}|${p}`} seriesId={t.series_id} period={p} />
      ))}
    </div>
  );
}
