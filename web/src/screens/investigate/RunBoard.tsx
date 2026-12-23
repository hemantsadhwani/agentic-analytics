// The run board: the Investigate page's centrepiece. Before a run it shows the design (gate,
// measure, planner; four specialists; checker, writer, run record; limits). During a run every
// node, card, line, bar and meter follows the live stream (board.ts says which signal drives
// what); nothing here is recorded or replayed.
import { useCallback, useEffect, useId, useRef, useState } from "react";
import { CheckCheck, ListTree, PenLine, Ruler, ScrollText, ShieldCheck, TriangleAlert } from "lucide-react";
import type { RunSnapshot } from "@/agui/run";
import type { InvestigateCaps } from "@/api/views";
import { formatUsd } from "@agentic/console-kit/format";
import { StatusPill } from "@agentic/console-kit/status-pill";
import { cn } from "@agentic/console-kit/cn";
import { AGENTS, boardModel, parallelSentence, seconds, type Band, type BoardModel, type Card, type Meter } from "./board";
import { RailNode } from "@agentic/console-kit/run-node";
import { AGENT_META, AgentHeader, TaskCard, stubCls } from "./parts";

const now = () => (globalThis.performance?.now ? globalThis.performance.now() : Date.now());

/** The page's clock, ticking only while a run is live (for the time meter and the timeline). */
function useClock(live: boolean): number | null {
  const [t, setT] = useState<number | null>(null);
  useEffect(() => {
    if (!live) return;
    const id = setInterval(() => setT(now()), 250);
    return () => clearInterval(id);
  }, [live]);
  return live ? t : null;
}

// Column centres for the lines under the planner and over the checker (lg: four columns, gap 12 px;
// rails: three nodes, gap 24 px).
const colCentre = (i: number) => `calc((100% - 36px) * ${(2 * i + 1) / 8} + ${12 * i}px)`;
const BUS = { left: colCentre(0), right: colCentre(0) };
const PLANNER_X = "calc(100% - (100% - 48px) / 6)";
const CHECKER_X = "calc((100% - 48px) / 6)";

function Lines({ board, where }: { board: BoardModel; where: "top" | "bottom" }) {
  const lit = where === "top" ? board.planner.state : board.checker.state;
  const drop = lit === "done" ? "bg-good" : lit === "active" ? "bg-primary" : "bg-border";
  return (
    <div aria-hidden className={cn("relative hidden lg:block", where === "top" ? "h-6" : "h-10")}>
      {where === "top" ? (
        <span className={cn("absolute top-0 bottom-0 w-0.5", drop)} style={{ left: PLANNER_X }} />
      ) : (
        <>
          {AGENTS.map((a, i) => (
            <span key={a} className={cn("absolute top-0 h-5 w-0.5 -translate-x-1/2", stubCls(board.columns[a].state))} style={{ left: colCentre(i) }} />
          ))}
          <span className="absolute top-5 bottom-0 w-0.5" style={{ left: CHECKER_X }}>
            <span className={cn("block h-full w-full", drop)} />
          </span>
        </>
      )}
      <span className={cn("absolute h-0.5 bg-border", where === "top" ? "bottom-0" : "top-5")} style={BUS} />
    </div>
  );
}

function Round({ board, round }: { board: BoardModel; round: 1 | 2 }) {
  const title = round === 1 ? "Round 1" : "Round 2 · after reading the findings";
  return (
    <section aria-label={title} className="space-y-2" data-round={round}>
      <p className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">{title}</p>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {AGENTS.map((a) => {
          const cards = board.columns[a].cards.filter((c) => c.round === round);
          const label = AGENT_META[a].label;
          if (cards.length)
            return (
              <ul key={a} aria-label={`${label}, ${title}`} className="min-w-0 space-y-2">
                {cards.map((c) => (
                  <TaskCard key={c.id} card={c} />
                ))}
              </ul>
            );
          if (round === 1 && board.columns[a].state === "unused")
            return (
              <p key={a} className="min-w-0 rounded-lg border border-dashed bg-muted p-2.5 text-xs text-muted-foreground" data-unused={a}>
                <span className="font-medium lg:sr-only">{label}: </span>
                Not needed for this question
              </p>
            );
          return <div key={a} aria-hidden className="hidden rounded-lg border border-dashed border-grid lg:block" />;
        })}
      </div>
    </section>
  );
}

/** The width of an element in pixels, kept current (for "does the label fit in its band"). */
function useWidth(): [(el: HTMLElement | null) => void, number] {
  const [w, setW] = useState(0);
  const ro = useRef<ResizeObserver | null>(null);
  const ref = useCallback((el: HTMLElement | null) => {
    ro.current?.disconnect();
    ro.current = null;
    if (!el || typeof ResizeObserver === "undefined") return;
    ro.current = new ResizeObserver((entries) => setW(entries[0]?.contentRect.width ?? 0));
    ro.current.observe(el);
  }, []);
  useEffect(() => () => ro.current?.disconnect(), []);
  return [ref, w];
}

/** about 6 px a character at 10 px, plus the band's padding */
const fits = (label: string, px: number) => px >= label.length * 6 + 10;

function Timeline({ board, run, clock }: { board: BoardModel; run: Pick<RunSnapshot, "startedAt" | "endedAt">; clock: number | null }) {
  const id = useId();
  const [track, trackW] = useWidth();
  const rows = board.cards.filter((c): c is Card & { t0: number } => c.t0 !== null);
  const origin = run.startedAt;
  const end = run.endedAt ?? clock ?? Math.max(origin ?? 0, ...rows.map((c) => c.t1 ?? c.t0), ...board.bands.map((b) => b.t1 ?? b.t0));
  const span = origin !== null ? Math.max(end - origin, 1) : 1;
  const at = (t0: number, t1: number | null) => {
    const a = Math.min(Math.max(((t0 - (origin ?? t0)) / span) * 100, 0), 99.5);
    const b = Math.min(Math.max((((t1 ?? end) - (origin ?? t0)) / span) * 100, a + 0.5), 100);
    return { a, w: b - a };
  };
  const pos = (t0: number, t1: number | null) => {
    const { a, w } = at(t0, t1);
    return { left: `${a}%`, width: `${w}%` };
  };
  const sentence = board.ok ? parallelSentence(board.cards) : null;
  const bands = board.bands.filter((b: Band) => origin !== null && b.t0 >= origin);
  return (
    <section aria-labelledby={id} className="space-y-2" data-testid="timeline">
      <h3 id={id} className="text-sm font-semibold">
        Timeline
      </h3>
      {sentence ? <p className="text-sm" data-testid="parallel">{sentence}</p> : null}
      {!rows.length || origin === null ? (
        <p className="text-sm text-muted-foreground">The timeline of a run appears here.</p>
      ) : (
        <div className="space-y-1">
          {bands.length ? (
            <div aria-hidden className="grid grid-cols-[2.5rem_minmax(0,1fr)] items-center gap-2 sm:grid-cols-[9rem_minmax(0,1fr)]">
              <span className="text-[11px] text-muted-foreground">Run</span>
              <div ref={track} className="relative h-4 overflow-hidden">
                {bands.map((b, i) => (
                  <span
                    key={i}
                    className="absolute inset-y-0 overflow-hidden rounded-sm border border-primary/20 bg-wash-info px-1 text-[10px] leading-[14px] whitespace-nowrap text-accent-foreground"
                    style={pos(b.t0, b.t1)}
                    title={b.name}
                    data-band={b.name}
                  >
                    {fits(b.name, (at(b.t0, b.t1).w / 100) * trackW) ? b.name : ""}
                  </span>
                ))}
              </div>
            </div>
          ) : null}
          <ol aria-label="Tasks on this page's clock" className="space-y-1">
            {rows.map((c) => (
              <li key={c.id} className="grid grid-cols-[2.5rem_minmax(0,1fr)] items-center gap-2 sm:grid-cols-[9rem_minmax(0,1fr)]" data-bar={c.id}>
                <span className="truncate text-xs tabular-nums">
                  {c.id}
                  <span className="hidden sm:inline"> · {AGENT_META[c.agent].label}</span>
                </span>
                <span className="relative block h-3 rounded-sm bg-muted">
                  <span className={cn("absolute inset-y-0 rounded-sm", AGENT_META[c.agent].bar)} style={pos(c.t0, c.t1)} />
                </span>
                <span className="sr-only">
                  {AGENT_META[c.agent].label}: {c.t1 !== null ? `${seconds(c.t1 - c.t0)} on this page's clock` : "still working"}
                </span>
              </li>
            ))}
          </ol>
          <div className="grid grid-cols-[2.5rem_minmax(0,1fr)] gap-2 sm:grid-cols-[9rem_minmax(0,1fr)]">
            <span />
            <span className="flex justify-between text-[11px] text-muted-foreground tabular-nums">
              <span>0 s</span>
              <span>{seconds(span)}</span>
            </span>
          </div>
          {bands.length ? (
            <p className="text-[11px] text-muted-foreground" data-testid="band-legend">
              Light bands, in order: {bands.map((b) => b.name.toLowerCase()).join(" · ")}
            </p>
          ) : null}
        </div>
      )}
      <p className="text-[11px] text-muted-foreground">Times as this page received the events.</p>
    </section>
  );
}

function MeterRow({ label, m, show, capText }: { label: string; m: Meter; show: (v: number) => string; capText: (c: number) => string }) {
  const value = m.value === null ? "–" : show(m.value);
  const text = m.cap !== null ? `${value} of ${capText(m.cap)}` : value;
  const pct = m.cap !== null && m.value !== null ? Math.min((m.value / m.cap) * 100, 100) : 0;
  return (
    <li className="space-y-1" data-meter={label}>
      <span className="flex items-center justify-between gap-2 text-xs">
        <span className="font-medium">{label}</span>
        <span className="tabular-nums">
          {text}
          {m.hit ? (
            <StatusPill tone="warn" className="ml-2">
              Limit reached
            </StatusPill>
          ) : null}
        </span>
      </span>
      {m.cap !== null ? (
        <span
          role="meter"
          aria-label={label}
          aria-valuemin={0}
          aria-valuemax={m.cap}
          aria-valuenow={m.value ?? 0}
          aria-valuetext={text}
          className="block h-1.5 overflow-hidden rounded-full bg-muted"
        >
          <span className={cn("block h-full rounded-full transition-[width] motion-reduce:transition-none", m.hit ? "bg-warning" : "bg-primary")} style={{ width: `${pct}%` }} />
        </span>
      ) : null}
    </li>
  );
}

export function RunBoard({
  run,
  caps,
}: {
  run: Pick<RunSnapshot, "steps" | "agents" | "state" | "status" | "error" | "startedAt" | "endedAt">;
  caps: InvestigateCaps | null;
}) {
  const id = useId();
  const clock = useClock(run.status === "running");
  const b = boardModel(run, caps, clock);
  return (
    <section aria-labelledby={id} className="space-y-4 rounded-2xl border bg-card p-4 text-left shadow-sm sm:p-6" data-testid="run-board" data-phase={b.phase}>
      <header className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <h2 id={id} className="text-xl font-bold tracking-tight">
          The run board
        </h2>
        <p className="text-sm text-muted-foreground">Every state on this board comes from the live run.</p>
      </header>
      <p className="sr-only" aria-live="polite">
        {b.stage}
      </p>

      <div>
        <ol aria-label="Before the agents" className="grid gap-3 sm:grid-cols-3 sm:gap-6">
          <RailNode first icon={ShieldCheck} name="Gate" tag="code" node={b.gate} />
          <RailNode icon={Ruler} name="Measure" tag="code" node={b.measure} />
          <RailNode icon={ListTree} name="Planner" tag="model, typed plan" node={b.planner} />
        </ol>
        <Lines board={b} where="top" />
        <ul aria-label="The four specialist agents" className="mt-4 grid gap-3 sm:grid-cols-2 lg:mt-0 lg:grid-cols-4">
          {AGENTS.map((a) => (
            <AgentHeader key={a} agent={a} state={b.columns[a].state} />
          ))}
        </ul>
        {b.rounds.length ? (
          <div className="mt-4 space-y-4">
            {b.rounds.map((r) => (
              <Round key={r} board={b} round={r} />
            ))}
          </div>
        ) : null}
        <Lines board={b} where="bottom" />
        <ol aria-label="After the agents" className="mt-4 grid gap-3 sm:grid-cols-3 sm:gap-6 lg:mt-0">
          <RailNode first icon={CheckCheck} name="Checker" tag="code" node={b.checker} />
          <RailNode icon={PenLine} name="Writer" tag="model, checked by code" node={b.writer} />
          <RailNode icon={ScrollText} name="Run record" tag="code" node={b.record} />
        </ol>
      </div>

      {b.partial ? (
        <p role="note" className="flex items-center gap-2 rounded-lg border border-warning/40 bg-wash-warn p-3 text-sm">
          <TriangleAlert aria-hidden className="size-4 shrink-0 text-warning" />
          Stopped at a limit. The answer names what did not finish.
        </p>
      ) : null}

      <div className="grid gap-5 border-t border-grid pt-4">
        <Timeline board={b} run={run} clock={clock} />
        <div className="space-y-2">
          <h3 className="text-sm font-semibold">Limits of one run</h3>
          <ul aria-label="Limits of one run" className="grid gap-3 sm:grid-cols-3">
            <MeterRow label="Model calls" m={b.meters.calls} show={(v) => String(v)} capText={(c) => String(c)} />
            <MeterRow label="Cost" m={b.meters.usd} show={formatUsd} capText={formatUsd} />
            <MeterRow label="Time" m={b.meters.time} show={seconds} capText={(c) => `${c / 1000} s`} />
          </ul>
        </div>
      </div>
    </section>
  );
}
