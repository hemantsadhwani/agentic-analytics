// One forecast review, kept current on the page (ADR-0036). The rules, all here:
//  * on mount: read the newest review of this series and month (the /api/me/ variant when
//    signed in, so the viewer's own flags are right);
//  * read again every 2 s while the agent works (submitted, working), every 10 s while it waits
//    for a demand planner (input_required); never once it has finished;
//  * stop while the tab is hidden (start again, at once, when it is shown);
//  * stop after 5 minutes: the panel then offers "Refresh", which starts the clock again;
//  * an error is one calm line; the last review read stays on screen.
import { useEffect, useRef, useState } from "react";
import { askReview, decideReview, lookupReview, type Outcome, type ReviewState, type ReviewView } from "@/api/reviews";

export const POLL_BUSY_MS = 2000;
export const POLL_WAITING_MS = 10_000;
export const POLL_FOR_MS = 5 * 60 * 1000;

/** How long until the next read, or null: do not read again. */
export function nextDelay(state: ReviewState | undefined): number | null {
  if (state === "submitted" || state === "working") return POLL_BUSY_MS;
  if (state === "input_required") return POLL_WAITING_MS;
  return null;
}

export type ReviewPanelState = {
  /** null until the first read answered */
  available: boolean | null;
  review: ReviewView | null;
  error: string;
  /** polling stopped after five minutes */
  stopped: boolean;
  busy: boolean;
};

const hidden = () => typeof document !== "undefined" && document.visibilityState === "hidden";

type Control = {
  refresh: () => void;
  act: (call: () => Promise<Outcome>) => Promise<void>;
  latestId: () => string | null;
};

export function useDemandReview(seriesId: string, period: string, signedIn: boolean) {
  const [s, setS] = useState<ReviewPanelState>({ available: null, review: null, error: "", stopped: false, busy: false });
  const ctl = useRef<Control | null>(null);

  // One effect owns the whole loop for this series, month and sign-in state: its timer, its
  // five-minute clock and the newest review it read. Actions reach it through `ctl`.
  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let since = Date.now();
    let stopped = false;
    let latest: ReviewView | null = null;
    let gen = 0; // a newer read or action wins over an older one that answers late

    function clear() {
      if (timer !== null) clearTimeout(timer);
      timer = null;
    }
    function schedule(review: ReviewView | null) {
      clear();
      const d = nextDelay(review?.state);
      if (d === null || hidden() || !alive) return;
      if (Date.now() - since + d > POLL_FOR_MS) {
        stopped = true;
        setS((p) => ({ ...p, stopped: true }));
        return;
      }
      timer = setTimeout(() => void read(), d);
    }
    function apply(o: Outcome) {
      if (o.ok) {
        latest = o.envelope.review;
        setS((p) => ({ ...p, available: o.envelope.available, review: o.envelope.review, error: "", busy: false }));
        if (o.envelope.available) schedule(o.envelope.review);
      } else {
        setS((p) => ({ ...p, available: p.available ?? false, error: o.message, busy: false }));
        schedule(latest); // keep trying on the same rhythm
      }
    }
    async function read() {
      const mine = ++gen;
      const o = await lookupReview(seriesId, period, signedIn);
      if (alive && mine === gen) apply(o);
    }
    function restart() {
      since = Date.now();
      stopped = false;
      setS((p) => ({ ...p, stopped: false }));
    }
    function onShow() {
      if (hidden()) clear();
      else if (!stopped && nextDelay(latest?.state) !== null) void read();
    }

    ctl.current = {
      refresh: () => {
        restart();
        void read();
      },
      act: async (call) => {
        clear();
        const mine = ++gen;
        setS((p) => ({ ...p, busy: true, error: "" }));
        const o = await call();
        if (!alive || mine !== gen) return;
        restart();
        apply(o);
      },
      latestId: () => latest?.id ?? null,
    };
    void read();
    document.addEventListener("visibilitychange", onShow);
    return () => {
      alive = false;
      clear();
      document.removeEventListener("visibilitychange", onShow);
    };
  }, [seriesId, period, signedIn]);

  return {
    ...s,
    refresh: () => ctl.current?.refresh(),
    ask: () => ctl.current?.act(() => askReview(seriesId, period)) ?? Promise.resolve(),
    /** "Run again": a new review of the same series and month; the new one is read like any other. */
    again: () => ctl.current?.act(() => askReview(seriesId, period, true)) ?? Promise.resolve(),
    decide: (decision: "approve" | "decline", comment: string) => {
      const id = ctl.current?.latestId();
      return id && ctl.current ? ctl.current.act(() => decideReview(id, decision, comment)) : Promise.resolve();
    },
  };
}
