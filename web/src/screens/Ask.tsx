import { useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router";
import { useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Search } from "lucide-react";
import { compatState } from "@/agui/compat";
import { makeRunInput } from "@/agui/run";
import { useAgui } from "@/agui/useAgui";
import { keys, useHealth } from "@/api/queries";
import type { Health } from "@/api/views";
import { useAuth } from "@/auth/AuthProvider";
import { AnswerView } from "@/blocks/AnswerView";
import type { Choice } from "@/blocks/model";
import { SignInButtons } from "@/components/Layout";
import { Button } from "@/components/ui/button";
import { Marketing } from "./Marketing";

export const MAX_Q = 300;
const RANGE =
  'Data runs from Dec 2010 to Jan 2014, so "this quarter" means the latest quarter in the data.';

export const CHIPS: { q: string; tag: string; text: string }[] = [
  {
    q: "What were sales by month in 2013?",
    tag: "Trend",
    text: "Sales by month, 2013",
  },
  {
    q: "What were sales of Mountain-200 by sales territory country in 2013?",
    tag: "Knowledge graph",
    text: "Mountain-200 by country, 2013",
  },
  {
    q: "Which states or provinces roll up to the Europe territory group?",
    tag: "Graph query",
    text: "Provinces that roll up to Europe",
  },
  // Ontology: what the agreed meaning (specs/metrics.yaml, specs/entities.yaml) does, one chip each.
  {
    q: "What were sales in Canada last month?",
    tag: "Ontology",
    text: 'One meaning of "sales": Canada, last month',
  },
  {
    q: "What was the margin on Road Bikes in 2013?",
    tag: "Ontology",
    text: '"Margin" has two meanings: it asks',
  },
  {
    q: "Total sales by reseller in 2013",
    tag: "Ontology",
    text: "Refuses a join that double-counts",
  },
  {
    q: "Internet sales in the North region in 2013",
    tag: "Ontology",
    text: "An unknown region is never dropped",
  },
  {
    q: "What was the profit on Mountain Bikes this quarter vs last year?",
    tag: "Two periods",
    text: "Mountain Bikes profit, this quarter vs last year",
  },
  {
    q: "What is the forecast for Bikes in Canada next quarter?",
    tag: "Forecast",
    text: "Bikes in Canada, next quarter",
  },
  {
    q: "Which road frame is the lightest?",
    tag: "Documents",
    text: "Lightest road frame",
  },
  {
    q: "What is the forecast for Mountain Bikes next quarter?",
    tag: "Refuses",
    text: "A forecast that does not exist",
  },
];

/** "Why did it change" investigations (ADR-0035): a plan, several agents at the same time, each
 *  finding checked by code. The same three chips on the public Ask page and in the signed-in chat. */
export const INVESTIGATE: string[] = [
  "Why did total sales fall in December 2013?",
  "Why did reseller sales jump in Q1 2013?",
  "Why did total units fall in June 2013?",
];

/** The "Investigate" chip row. `onPick` asks (Ask page) or fills the box (signed-in chat). */
export function InvestigateChips({ onPick, disabled, className }: { onPick: (q: string) => void; disabled?: boolean; className?: string }) {
  return (
    <div className={className ?? "flex flex-wrap items-center gap-2"} role="group" aria-label="Investigate">
      <span className="mr-0.5 text-xs font-semibold tracking-wider text-muted-foreground uppercase">Investigate</span>
      {INVESTIGATE.map((q) => (
        <button
          key={q}
          type="button"
          disabled={disabled}
          onClick={() => onPick(q)}
          className="inline-flex items-center rounded-full border border-primary/40 bg-card px-3 py-1 text-left text-[13.5px] font-medium hover:border-ring disabled:opacity-60"
        >
          {q}
        </button>
      ))}
    </div>
  );
}

/** The budget line under the question box, exactly as app.js wrote it. */
export function healthLine(h: Health | undefined): string {
  if (!h) return RANGE;
  if (!h.enabled) return "Paused by the owner.";
  const parts: string[] = [];
  if (h.calls !== null)
    parts.push(`Today: ${h.calls} of ${h.callCap ?? "?"} questions used.`);
  if (h.noForecastStore) parts.push("No forecast store loaded yet.");
  parts.push(RANGE);
  return parts.join(" ");
}

export function Ask() {
  const [params] = useSearchParams();
  const [text, setText] = useState("");
  const [asked, setAsked] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const run = useAgui();
  const health = useHealth();
  const qc = useQueryClient();
  const auth = useAuth();
  const { run: start } = run;

  const ask = useCallback(
    async (question: string, metric?: string) => {
      setAsked(question);
      const forwarded: Record<string, string> = metric ? { metric } : {};
      await start({
        endpoint: "/api/agui",
        fallback: "/api/ask",
        input: makeRunInput(question, forwarded),
        fallbackBody: metric ? { question, metric } : { question },
        adapt: (b) => ({ state: compatState(b) }),
      });
      void qc.invalidateQueries({ queryKey: keys.health });
    },
    [start, qc],
  );

  // /?q=<question> fills the box and asks, as before (once per address).
  const preset = params.get("q");
  const done = useRef<string | null>(null);
  useEffect(() => {
    if (preset && preset.length <= MAX_Q && done.current !== preset) {
      done.current = preset;
      setText(preset);
      void ask(preset);
    }
  }, [preset, ask]);

  const onChoice = (c: Choice) => {
    if (c.question) {
      setText(c.question);
      void ask(c.question);
    } else if (c.metric) {
      void ask(asked, c.metric);
    }
  };

  const busy = run.status === "running";

  return (
    <>
      <section
        id="ask"
        className="relative overflow-hidden px-6 pt-14 pb-8 text-center"
      >
        <div className="mx-auto flex max-w-6xl flex-col items-center">
          <p className="mb-4 inline-flex items-center gap-2 rounded-full border bg-card px-3.5 py-1 text-[13px] font-medium text-ink2 shadow-sm">
            <span aria-hidden className="size-2 rounded-full bg-good" />
            Live demo on AWS in Mumbai · public sample data
          </p>
          <h1 className="max-w-4xl text-4xl leading-tight font-bold tracking-tight text-balance sm:text-5xl">
            Sales answers in plain English.{" "}
            <span className="text-primary">Every number checked.</span>
          </h1>
          <p className="mt-4 mb-7 max-w-3xl text-lg text-ink2 text-pretty">
            An AI sales assistant. It answers questions, forecasts demand and
            drafts reports. A model writes the words; code checks every number
            before you see it.
          </p>

          <div className="w-full max-w-3xl rounded-2xl border bg-card p-2.5 pb-1.5 text-left shadow-lg focus-within:border-ring">
            <form
              className="relative flex gap-2"
              autoComplete="off"
              onSubmit={(e) => {
                e.preventDefault();
                const q = text.trim();
                if (q) void ask(q);
              }}
            >
              <label htmlFor="q" className="sr-only">
                Your question
              </label>
              <Search
                aria-hidden
                className="pointer-events-none absolute top-1/2 left-4 size-5 -translate-y-1/2 text-muted-foreground"
              />
              <input
                id="q"
                ref={input}
                name="q"
                type="text"
                maxLength={MAX_Q}
                required
                placeholder="Ask a sales question"
                value={text}
                onChange={(e) => setText(e.target.value)}
                className="min-w-0 flex-1 rounded-xl bg-transparent py-3.5 pr-3 pl-12 text-[17px] outline-none placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-ring"
              />
              <Button type="submit" size="lg" disabled={busy}>
                Ask
                <ArrowRight aria-hidden />
              </Button>
            </form>
            <div className="mt-2 flex flex-wrap items-center gap-2 border-t border-grid px-1.5 pt-3 pb-1">
              <span className="mr-0.5 text-xs font-semibold tracking-wider text-muted-foreground uppercase">
                Try
              </span>
              {CHIPS.map((c) => (
                <button
                  key={c.q}
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    setText(c.q);
                    void ask(c.q);
                  }}
                  className="inline-flex items-center gap-2 rounded-full border bg-card py-1 pr-3 pl-1 text-left text-[13.5px] font-medium hover:border-ring disabled:opacity-60"
                >
                  <span className="rounded-full bg-accent px-2 py-0.5 text-[11px] font-semibold text-accent-foreground">
                    {c.tag}
                  </span>
                  {c.text}
                </button>
              ))}
            </div>
            <InvestigateChips
              disabled={busy}
              onPick={(q) => {
                setText(q);
                void ask(q);
              }}
              className="flex flex-wrap items-center gap-2 px-1.5 pt-2 pb-1"
            />
            <p
              className="px-2 py-1.5 text-[13px] text-muted-foreground"
              data-testid="budget"
            >
              {healthLine(health.data)}
            </p>
          </div>

          <div className="mt-6 w-full">
            <AnswerView run={run} question={asked} onChoice={onChoice} />
          </div>

          {auth.status === "out" ? (
            <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
              <SignInButtons hero />
              {!auth.google ? (
                <span className="text-sm text-muted-foreground">
                  For invited users: your own chat, memory and reports.
                </span>
              ) : null}
            </div>
          ) : null}
          {auth.status === "out" && auth.google ? (
            <p className="mt-2 text-sm text-muted-foreground">
              Sign in with Google to try your own chat and reports. We keep your
              first name, not your e-mail, on shared pages.
            </p>
          ) : null}
          <p className="mt-3 text-[13px] text-muted-foreground">
            Questions are logged for 14 days (30 on the production site),
            without your IP address. Please do not type personal data.
          </p>
        </div>
      </section>
      <Marketing />
    </>
  );
}
