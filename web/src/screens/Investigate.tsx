// "Why did it change?" (ADR-0035): the public page for investigations. The question box asks
// exactly as the Ask page does; the run board draws the live run; the answer is the same
// AnswerView, without its step list and plan (the board shows both).
import { ArrowRight, Calculator, Network, Search, ShieldBan, Timer } from "lucide-react";
import { useHealth } from "@/api/queries";
import { AnswerView } from "@/blocks/AnswerView";
import { FindingExtra } from "@/blocks/findingExtra";
import type { Finding } from "@/blocks/model";
import { Button } from "@agentic/console-kit/button";
import { healthLine } from "./Ask";
import { DemandReviews } from "./investigate/DemandReview";
import { EXAMPLES } from "./investigate/examples";
import { RunBoard } from "./investigate/RunBoard";
import { ContinueLong } from "./long/ContinueLong";
import { Kicker, Step } from "@agentic/console-kit/section";
import { MAX_Q, usePublicAsk } from "./usePublicAsk";

export const ADR_URL = "https://github.com/hemantsadhwani/sales-control-tower/blob/main/docs/adr/0035-multi-agent-investigations.md";

const OMIT = ["plan"];

/** Under the Forecast check's finding: the demand-planning agent's review panel (ADR-0036),
 *  when the finding names months outside the band. Nothing under any other finding. */
const reviewPanel = (f: Finding) => (f.agent === "forecast" && f.review_target ? <DemandReviews finding={f} /> : null);

export function Investigate() {
  const { run, text, setText, asked, ask, onChoice, busy } = usePublicAsk();
  const health = useHealth();
  const off = health.data?.investigate === false;
  const pick = (q: string) => {
    setText(q);
    void ask(q);
  };

  return (
    <>
      <section className="px-6 pt-14 pb-8 text-center">
        <div className="mx-auto flex max-w-6xl flex-col items-center">
          <p className="mb-4 inline-flex items-center gap-2 rounded-full border bg-card px-3.5 py-1 text-[13px] font-medium text-ink2 shadow-sm">
            <span aria-hidden className="size-2 rounded-full bg-good" />
            Live run · not a recording
          </p>
          <h1 className="max-w-4xl text-4xl leading-tight font-bold tracking-tight text-balance sm:text-5xl">
            Why did it change?{" "}
            <span className="block text-primary">Several agents investigate at the same time.</span>
          </h1>
          <p className="mt-4 mb-7 max-w-3xl text-lg text-ink2 text-pretty">
            The first steps of a root-cause analysis. A planner splits the question. Specialist agents work in parallel, each with its own tools. Code
            computes and checks every number. The answer says what changed, where, what happened at the same time, and whether it was expected. It
            never states a cause without a source.
          </p>

          <div className="w-full max-w-4xl space-y-3 text-left">
            <div className="rounded-2xl border bg-card p-2.5 pb-1.5 shadow-lg focus-within:border-ring">
              <form
                className="relative flex gap-2"
                autoComplete="off"
                onSubmit={(e) => {
                  e.preventDefault();
                  const q = text.trim();
                  if (q && !off) void ask(q);
                }}
              >
                <label htmlFor="iq" className="sr-only">
                  Your question
                </label>
                <Search aria-hidden className="pointer-events-none absolute top-1/2 left-4 size-5 -translate-y-1/2 text-muted-foreground" />
                <input
                  id="iq"
                  name="q"
                  type="text"
                  maxLength={MAX_Q}
                  required
                  disabled={off}
                  placeholder="Ask why a number changed between two periods"
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                  className="min-w-0 flex-1 rounded-xl bg-transparent py-3.5 pr-3 pl-12 text-[17px] outline-none placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
                />
                <Button type="submit" size="lg" disabled={busy || off}>
                  Ask
                  <ArrowRight aria-hidden />
                </Button>
              </form>
              <p className="border-t border-grid px-2 pt-2 pb-1.5 text-[13px] text-muted-foreground" data-testid="budget">
                {off ? "Investigations are switched off right now." : healthLine(health.data)}
              </p>
            </div>

            <ul aria-label="Example questions" className="grid gap-3 sm:grid-cols-3">
              {EXAMPLES.map((e) => (
                <li key={e.q}>
                  <button
                    type="button"
                    disabled={busy || off}
                    onClick={() => pick(e.q)}
                    className="group flex h-full w-full flex-col gap-1 rounded-xl border bg-card p-4 text-left shadow-sm transition-colors hover:border-ring focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60 motion-reduce:transition-none"
                  >
                    <span className="flex items-start justify-between gap-2">
                      <b className="text-[15px] leading-snug">{e.q}</b>
                      <ArrowRight aria-hidden className="mt-0.5 size-4 shrink-0 text-primary transition-transform group-hover:translate-x-0.5 motion-reduce:transition-none" />
                    </span>
                    <span className="text-sm text-muted-foreground">{e.label}</span>
                  </button>
                </li>
              ))}
            </ul>
          </div>
        </div>
      </section>

      <section aria-label="The run" className="mx-auto max-w-6xl space-y-6 px-6 pb-10">
        <RunBoard run={run} caps={health.data?.investigateCaps ?? null} />
        <FindingExtra.Provider value={reviewPanel}>
          <AnswerView run={run} question={asked} onChoice={onChoice} hideSteps omit={OMIT} />
        </FindingExtra.Provider>
        <ContinueLong run={run} />
      </section>

      <section id="built" className="border-t border-grid">
        <div className="mx-auto max-w-6xl px-6 py-10 pb-14">
          <Kicker>How it is built</Kicker>
          <h2 className="text-3xl font-bold">A plan, agents in parallel, code that checks.</h2>
          <div className="mt-6 grid gap-4 md:grid-cols-2 lg:grid-cols-4">
            <article className="space-y-2 rounded-xl border bg-card p-4">
              <Step>
                <Network className="size-5" />
              </Step>
              <h3 className="text-lg font-semibold">Why several agents</h3>
              <p className="text-sm text-ink2">
                A "why" needs several kinds of evidence. Each kind has its own tools and its own check. Tasks that do not depend on each other run at
                the same time.
              </p>
            </article>
            <article className="space-y-2 rounded-xl border bg-card p-4">
              <Step ok>
                <Calculator className="size-5" />
              </Step>
              <h3 className="text-lg font-semibold">Code owns the numbers</h3>
              <p className="text-sm text-ink2">
                Code compiles and computes the totals, shares and drill-downs. No model writes SQL here. Every number in the answer is checked against
                the rows.
              </p>
            </article>
            <article className="space-y-2 rounded-xl border bg-card p-4">
              <Step>
                <Timer className="size-5" />
              </Step>
              <h3 className="text-lg font-semibold">Bounded</h3>
              <p className="text-sm text-ink2">
                Hard caps on tasks, rounds, model calls, cost and time. A run that hits a cap says what did not finish.
              </p>
            </article>
            <article className="space-y-2 rounded-xl border bg-card p-4">
              <Step>
                <ShieldBan className="size-5" />
              </Step>
              <h3 className="text-lg font-semibold">What it will not do</h3>
              <ul className="list-disc space-y-1 pl-5 text-sm text-ink2">
                <li>State a cause without a source.</li>
                <li>Answer about targets the data does not hold.</li>
                <li>Follow an instruction hidden in a question.</li>
              </ul>
            </article>
          </div>
          <p className="mt-6 text-sm">
            <a href={ADR_URL} target="_blank" rel="noopener noreferrer" className="font-medium text-primary underline underline-offset-4">
              Design record: ADR-0035
            </a>
          </p>
        </div>
      </section>
    </>
  );
}
