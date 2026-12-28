import { Ban, Check, CircleDashed, CircleX, Loader2, Route, Workflow } from "lucide-react";
import type { Plan, PlanTask } from "@/blocks/model";
import { formatNumber, formatUsd } from "@agentic/console-kit/format";
import { AGENT, PLAN_STATUS, TASK_STATUS, TONE } from "@/blocks/labels";
import { StatusPill } from "@agentic/console-kit/status-pill";
import { cn } from "@agentic/console-kit/cn";

/** "1,195 ms": the wire's own milliseconds, as sent (the page never computes a number). */
export function formatMs(ms: number | null | undefined): string | null {
  if (ms === null || ms === undefined) return null;
  return `${formatNumber(ms)} ms`;
}

const ICON = {
  queued: CircleDashed,
  running: Loader2,
  done: Check,
  failed: CircleX,
  skipped: Ban,
} as const;

const LANE = {
  queued: "border-dashed",
  running: "border-primary/50 bg-wash-info/40",
  done: "",
  failed: "border-bad/40",
  skipped: "border-dashed opacity-80",
} as const;

function Lane({ task }: { task: PlanTask }) {
  const status = task.status ?? "queued";
  const Icon = ICON[status] ?? CircleDashed;
  const time = formatMs(task.ms);
  const steps = task.steps ?? [];
  return (
    <li
      className={cn("flex min-w-0 flex-col gap-1.5 rounded-lg border bg-card p-3", LANE[status])}
      data-task={task.id}
      data-status={status}
      aria-label={`${task.label || AGENT[task.agent] || task.agent}: ${TASK_STATUS[status] ?? status}`}
    >
      <div className="flex flex-wrap items-center gap-2">
        <Icon
          aria-hidden
          className={cn(
            "size-4 shrink-0",
            status === "running" && "animate-spin text-primary motion-reduce:animate-none",
            status === "done" && "text-good",
            status === "failed" && "text-bad",
            (status === "queued" || status === "skipped") && "text-muted-foreground",
          )}
        />
        <span className="text-sm font-semibold">{task.label || AGENT[task.agent] || task.agent}</span>
        {task.round === 2 ? (
          <span className="rounded-full border px-1.5 text-[11px] font-medium text-muted-foreground">Follow-up</span>
        ) : null}
        <StatusPill tone={TONE[status] ?? "neutral"} className="ml-auto">
          {TASK_STATUS[status] ?? status}
        </StatusPill>
      </div>
      <p className="text-sm text-ink2">{task.ask}</p>
      {steps.length ? (
        <ul className="flex flex-wrap gap-1.5" aria-label="What this agent did">
          {steps.map((s, i) => (
            <li key={i} className="rounded-md border bg-muted px-1.5 py-0.5 text-xs">
              {s}
            </li>
          ))}
        </ul>
      ) : null}
      {task.note ? <p className="text-xs text-muted-foreground">{task.note}</p> : null}
      {time ? <p className="mt-auto text-xs text-muted-foreground tabular-nums">{time}</p> : null}
    </li>
  );
}

function Round({ title, tasks }: { title: string; tasks: PlanTask[] }) {
  const running = tasks.filter((t) => t.status === "running").length;
  return (
    <div className="space-y-2">
      <p className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">
        {title}
        {running > 1 ? <span className="ml-2 font-medium normal-case tracking-normal text-primary">running at the same time</span> : null}
      </p>
      <ol className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
        {tasks.map((t) => (
          <Lane key={t.id} task={t} />
        ))}
      </ol>
    </div>
  );
}

/** The investigation's plan: one lane per task, side by side, so tasks that run together are
 *  seen together. Status is a word and an icon, never colour alone. The plan says honestly who
 *  made it: code, the planner model, or the code's standard plan when the model's plan did not
 *  pass; and, in one line, why the planner was or was not asked. */
export function PlanBlock({ block }: { block: Plan }) {
  const tasks = block.tasks ?? [];
  const first = tasks.filter((t) => (t.round ?? 1) === 1);
  const second = tasks.filter((t) => t.round === 2);
  const totals = [
    `${formatNumber(block.model_calls ?? 0)} model ${(block.model_calls ?? 0) === 1 ? "call" : "calls"}`,
    formatUsd(block.cost_usd ?? 0),
    formatMs(block.ms ?? 0),
  ].filter(Boolean);
  return (
    <section aria-label="The plan" className="space-y-3 rounded-xl border p-4">
      <header className="flex flex-wrap items-center gap-2">
        <Workflow aria-hidden className="size-5 text-primary" />
        <h3 className="text-base font-semibold">The plan</h3>
        <span className="rounded-full border bg-muted px-2 py-0.5 text-xs" data-testid="plan-by">
          {block.plan_note
            ? block.plan_by === "planner" ? "Plan by code, then the planner" : "Plan by code"
            : block.plan_by === "planner" ? "Plan by the planner" : "Standard plan (the planner's plan did not pass the checks)"}
        </span>
        <StatusPill tone={TONE[block.status] ?? "neutral"} className="ml-auto">
          {PLAN_STATUS[block.status] ?? block.status}
        </StatusPill>
      </header>
      {block.plan_note ? <p className="text-sm" data-testid="plan-note">{block.plan_note}</p> : null}
      {block.understood?.length ? (
        <ul className="space-y-0.5 text-sm text-muted-foreground" aria-label="What is compared">
          {block.understood.map((u, i) => (
            <li key={i} className="flex gap-1.5">
              <Route aria-hidden className="mt-0.5 size-3.5 shrink-0" />
              {u}
            </li>
          ))}
        </ul>
      ) : null}
      {first.length ? <Round title="Round 1" tasks={first} /> : null}
      {second.length ? <Round title="Round 2: follow-ups after round 1 was checked" tasks={second} /> : null}
      {!tasks.length ? <p className="text-sm text-muted-foreground">Making the plan…</p> : null}
      <p className="text-xs text-muted-foreground tabular-nums">{totals.join(" · ")}</p>
    </section>
  );
}
