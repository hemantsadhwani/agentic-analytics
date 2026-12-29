// Forecast reviews by the demand-planning agent (ADR-0036), as the service sends them
// (agentic_reporting/core/demand_review/views.py ReviewView), written by hand for the page's tests.
// The June 2013 case: total units, forecast (p50) 11,505 against an actual of 9,662, outside
// the 80% band. The model rows are FIXTURE numbers (tests/demand_agent/test_demand_review_fake.py has the
// same ones); the real agent computes its own. `juneAnswer` is the investigation's answer for
// "Why did total units fall in June 2013?" with the Forecast check offering that month for review.
// No relative-path aliases: Playwright imports this.
import type { ReviewView, VerdictView } from "../api/reviews";
import type { AnswerState, Finding } from "../blocks/model";
import { findings, investigationAnswer, investigationEvents } from "./investigation";

export const Q_JUNE = "Why did total units fall in June 2013?";
export const TASK_ID = "6da3054e-bb0b-44b0-9998-217d124b604d";
export const TRACE_ID = "799e8a93c70f44a5b8c27c67acdbe7e4";
export const CARD_URL = "https://demand.example/.well-known/agent-card.json";

const MODELS: [string, boolean, boolean, number, number, number, number][] = [
  ["auto_arima", true, false, 9.8, 1.2, 11505, 19.1],
  ["auto_ets", false, false, 10.4, -0.6, 10444, 8.1],
  ["theta", false, false, 10.9, 2.3, 11720, 21.3],
  ["mstl", false, false, 11.6, 0.4, 11880, 23],
  ["lightgbm", false, false, 12.2, -1.9, 10610, 9.8],
  ["croston", false, false, 14.8, 3.1, 12010, 24.3],
  ["seasonal_naive", false, true, 16.5, -2.4, 13230, 36.9],
  ["naive", false, true, 18.9, 0.7, 14973, 55],
];

export const NOTE = "June fell below every model's band. The champion still leads over the backtest; watch July before changing it.";

export const verdict: VerdictView = {
  kind: "forecast_review",
  version: 1,
  review_id: TASK_ID,
  series_id: "total",
  period: "2013-06",
  record: { forecast_p50: 11505, p10: 10784, p90: 20197, actual: 9662, band_level: 80, inside_band: false, error_pct: 19.07 },
  champion: "auto_arima",
  best_other: "auto_ets",
  gain_pct: -6.1,
  // listed by WAPE with the champion NOT first, so the tests prove the page puts it first
  models: [...MODELS.slice(1, 3), MODELS[0]!, ...MODELS.slice(3)].map(([model_name, is_champion, is_baseline, wape_pct, bias_pct, forecast, error_pct]) => ({
    model_name,
    is_champion,
    is_baseline,
    wape_pct,
    bias_pct,
    forecast,
    error_pct,
  })),
  miss: { abs_error_pct: 19.07, typical_abs_error_pct: 7.4, times_typical: 2.58, closer_models: ["auto_ets"] },
  verdict: "watch",
  reasons: [
    "The champion auto_arima missed 2013-06 by 19.1%, 2.6 times its typical miss of 7.4%.",
    "auto_ets missed by 8.1%, under half the champion's miss.",
    "auto_arima keeps the lowest WAPE over every origin: 9.8% against 10.4%.",
  ],
  note: NOTE,
  note_source: "model",
  basis: {
    store_run_id: "run-20261215-0412",
    trained_through: "2014-01",
    data_hash: "sha256:9f2c41d0",
    git_commit: "941b1d0",
    origins: ["2013-01", "2013-02", "2013-03", "2013-04", "2013-05", "2013-06"],
    models: MODELS.map((m) => m[0]),
  },
  model_calls: 1,
  cost_usd: 0.0004,
  seconds: 6.2,
  sign_off: null,
};

const base: ReviewView = {
  id: TASK_ID,
  state: "submitted",
  status_text: "",
  series_id: "total",
  period: "2013-06",
  verdict: null,
  refusal: null,
  sign_off: null,
  requested_by_you: false,
  can_sign: false,
  sign_block: "",
  not_understood: false,
  agent: { name: "demand-planning-agent", card_url: CARD_URL, protocol: "A2A 1.0", binding: "HTTP+JSON", task_id: TASK_ID },
  trace_id: TRACE_ID,
  updated_at: "2026-12-17T09:30:00Z",
};

export function review(over: Partial<ReviewView> = {}): ReviewView {
  return { ...base, ...over };
}

/** The same month where another model beats the champion by more than the promotion gate's
 *  margin (5%): auto_ets's WAPE 9.2 against auto_arima's 9.8, a 6.1% gain. This verdict proposes
 *  a model change, so the agent waits for a demand planner. */
export const RE_EVALUATE_NOTE = "June 2013 sold 9,662 units against a forecast of 11,505. auto_ets has a 6.1% lower WAPE than the champion auto_arima. Raise this series at the next model review.";
export const reEvaluateVerdict: VerdictView = {
  ...verdict,
  best_other: "auto_ets",
  gain_pct: 6.1,
  models: verdict.models.map((m) => (m.model_name === "auto_ets" ? { ...m, wape_pct: 9.2 } : m)),
  verdict: "re_evaluate",
  reasons: [
    "The champion auto_arima missed 2013-06 by 19.1%, 2.6 times its typical miss of 7.4%.",
    "auto_ets beats auto_arima on this series: its WAPE is 6.1% lower.",
    "1 of 7 other models missed this month by less than half as much: auto_ets.",
  ],
  note: RE_EVALUATE_NOTE,
};

/** The agent's own closing sentences (its status line), one per ending, and a replaced review's. */
export const AGENT_DONE_TEXT = "The review is complete. The verdict proposes no model change, so no sign-off is needed.";
export const AGENT_WAITS_TEXT = "The review is ready. This verdict proposes a model change, so a demand planner must approve or decline it.";
export const REPLACED_TEXT = "Replaced by a newer review of the same series and month.";

export const submittedReview = review({ requested_by_you: true });
export const workingReview = review({ state: "working", status_text: "Re-testing model 3 of 8: auto_ets" });
/** A watch verdict: the agent completed the review itself, no sign-off asked for. */
export const agentCompletedReview = review({ state: "completed", status_text: AGENT_DONE_TEXT, verdict, requested_by_you: true });
/** A re_evaluate verdict, waiting for a demand planner; the viewer may sign (a planner who did not ask). */
export const waitingReview = review({ state: "input_required", status_text: AGENT_WAITS_TEXT, verdict: reEvaluateVerdict, can_sign: true });
/** The re_evaluate verdict, approved by a demand planner on 17 Dec 2026. */
export const signedReview = review({
  state: "completed",
  status_text: "Signed off by a demand planner.",
  verdict: { ...reEvaluateVerdict, sign_off: { decision: "approve", comment: "Agreed: raise it at the January review.", at: "2026-12-17T10:02:00Z" } },
  sign_off: { decision: "approve", comment: "Agreed: raise it at the January review.", at: "2026-12-17T10:02:00Z", by_you: false },
});
/** A waiting review that "Run again" replaced: the agent canceled it, with no refusal. */
export const replacedReview = review({ state: "canceled", status_text: REPLACED_TEXT });
/** A new review after "Run again": a new task, back at the first step. */
export const AGAIN_TASK_ID = "a41c7e02-5f3b-4d8e-9c21-0b6f2d9e7a15";
export const againReview = review({ id: AGAIN_TASK_ID, agent: { ...base.agent, task_id: AGAIN_TASK_ID }, requested_by_you: true });
export const refusedReview = review({
  state: "rejected",
  refusal: { code: "inside_band", message: "The agent's own record says June 2013 fell inside the band." },
});

export const envelope = (r: ReviewView | null, available = true) => ({ available, review: r });

/** The Forecast check's finding for June 2013, offering that month for review. */
export const juneForecast: Finding = {
  ...findings.forecast!,
  title: "Forecast against actual (total)",
  lines: ["Forecast for total units in 2013-06 (p50): 11,505; actual 9,662: outside the 80% band."],
  table: { type: "table", columns: ["period", "p10", "p50", "p90", "actual"], rows: [["2013-06", null, 11505, null, 9662]], truncated: false },
  queries: ['forecast_vs_actual {"from_period": "2013-06", "level": "total", "to_period": "2013-06"}'],
  checked: true,
  note: "One-month-ahead backtest forecast; the band is the 80% interval (p10 to p90). Outside the band: 2013-06.",
  review_target: { series_id: "total", periods: ["2013-06"] },
};

/** The checked answer of the June question: the December run's shape, the June forecast finding. */
export const juneAnswer: AnswerState = {
  ...investigationAnswer,
  question: Q_JUNE,
  blocks: investigationAnswer.blocks
    .filter((b) => b.type !== "data_notes")
    .map((b) =>
      b.type === "summary"
        ? { ...b, text: "Total units fell from 14,973 in May 2013 to 9,662 in June 2013 (-5,311, -35.5%). Reseller accounts for 111.8% of the fall, while Internet moved the other way." }
        : b.type === "finding" && b.agent === "forecast"
          ? juneForecast
          : b,
    ),
};

export function juneEvents() {
  return investigationEvents(juneAnswer);
}
