import { useState } from "react";
import { Button } from "@agentic/console-kit/button";
import { StatusPill, type Tone } from "@agentic/console-kit/status-pill";
import { type LongJob, moves, useCase, useLongJob, useSayLong } from "@/api/long";
import { when } from "../Reports";
import { STATUS, whereItIs } from "./words";

const TASK_TONE: Record<string, Tone> = { done: "good", failed: "bad", skipped: "neutral", waiting: "neutral" };
const OVER = new Set(["approved", "rejected", "cancelled", "expired", "stopped", "failed"]);

/** One long investigation as the server says it is now; asked again while it can still change (``pace``). */
export function JobView({ id }: { id: string }) {
  const q = useLongJob(id);
  if (q.isPending) return <p className="mt-6 text-sm text-muted-foreground">Loading the investigation…</p>;
  if (!q.data) return null;
  if (!q.data.ok) return <p role="alert" className="mt-6 text-sm">{q.data.message}</p>;
  const job = q.data.body;
  const status = STATUS[job.status];
  return (
    <article aria-label={job.question} className="mt-6 space-y-4 rounded-xl border p-4">
      <header className="space-y-1">
        <h2 className="text-lg font-semibold">{job.question}</h2>
        <p className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground" role="status">
          <StatusPill tone={status.tone}>{status.label}</StatusPill>
          {whereItIs(job)}
        </p>
        <p className="text-sm text-muted-foreground">
          Asked {when(job.asked_at)} UTC · ${(job.spent_usd ?? 0).toFixed(4)} of ${job.budget_usd.toFixed(2)} · {job.model_calls ?? 0} model {job.model_calls === 1 ? "call" : "calls"}
          {job.status === "waiting" && job.waits_until ? ` · waits until ${when(job.waits_until)} UTC` : ""}
        </p>
      </header>
      {job.answer ? <Answer job={job} /> : null}
      {job.can_decide ? <Gate id={job.id} /> : null}
      <Tasks job={job} />
      {job.mine && !OVER.has(job.status) && !job.decision ? <Stop id={job.id} /> : null}
      {OVER.has(job.status) ? null : (
        <p className="text-sm text-muted-foreground">
          You can close this page and come back. While it is open it looks again every {moves(job) ? "5" : "20"} seconds.
        </p>
      )}
    </article>
  );
}

function Answer({ job }: { job: LongJob }) {
  const answer = job.answer!;
  const notes = answer.investigation.data_notes ?? [];
  return (
    <section aria-label="The answer" className="space-y-2 rounded-lg border bg-card p-3">
      {job.status === "waiting" ? <p className="text-sm font-medium text-warning">Checked by code, not approved yet.</p> : null}
      <p>{answer.text}</p>
      {notes.map((note) => (
        <p key={note} className="text-sm text-muted-foreground">{note}</p>
      ))}
      {answer.data_as_of ? <p className="text-sm text-muted-foreground">Data up to {answer.data_as_of}.</p> : null}
      {(answer.similar ?? []).map((used) => (
        <SimilarCase key={used.id} id={used.id} holds={used.holds} />
      ))}
      <details>
        <summary className="cursor-pointer text-sm text-primary">What was found</summary>
        <ul className="mt-2 space-y-2 text-sm">
          {(answer.investigation.findings ?? []).map((finding, i) => (
            <li key={`${finding.task_id}-${i}`}>
              <b>{finding.title}</b>
              {(finding.lines ?? []).map((line) => (
                <span key={line} className="block text-ink2">{line}</span>
              ))}
            </li>
          ))}
        </ul>
      </details>
    </section>
  );
}

/** A past case that was tested first. Its details are asked for on a click: the server checks the right again. */
function SimilarCase({ id, holds }: { id: string; holds: boolean }) {
  const [open, setOpen] = useState(false);
  const q = useCase(id, open);
  return (
    <div className="text-sm">
      <Button type="button" variant="link" size="sm" aria-expanded={open} onClick={() => setOpen(!open)}>
        A similar past case was used ({holds ? "today says the same" : "today says otherwise"})
      </Button>
      {open && q.data ? (
        <p className="text-muted-foreground">
          {q.data.ok ? `${q.data.body.question} (${q.data.body.periods.join(" to ")}). The change sat in: ${q.data.body.place}.` : "That past case is not there any more."}
        </p>
      ) : null}
    </div>
  );
}

function Tasks({ job }: { job: LongJob }) {
  const tasks = job.tasks ?? [];
  if (!tasks.length) return null;
  const rounds = [...new Set(tasks.map((task) => task.round))];
  return (
    <section aria-label="What was tested" className="space-y-3">
      {rounds.map((round) => (
        <div key={round}>
          <h3 className="text-sm font-semibold">Round {round}</h3>
          <ul className="mt-1 space-y-1 text-sm">
            {tasks.filter((task) => task.round === round).map((task) => (
              <li key={task.id} className="flex flex-wrap items-center gap-2">
                <StatusPill tone={TASK_TONE[task.status] ?? "neutral"}>{task.status}</StatusPill>
                <span>
                  {task.label}: {task.ask}
                </span>
                {task.note ? <span className="text-muted-foreground">{task.note}</span> : null}
              </li>
            ))}
          </ul>
        </div>
      ))}
    </section>
  );
}

function Refusal({ text }: { text: string }) {
  return text ? <p role="alert" className="text-sm font-medium text-bad">{text}</p> : null;
}

function Stop({ id }: { id: string }) {
  const say = useSayLong(id);
  return (
    <div className="space-y-2">
      <Button type="button" variant="outline" disabled={say.isPending} onClick={() => say.mutate({ decision: "cancel" })}>
        Stop this investigation
      </Button>
      <Refusal text={say.data && !say.data.ok ? say.data.message : ""} />
    </div>
  );
}

/** Shown only when the server says this person may decide; it checks the role again on the click. */
function Gate({ id }: { id: string }) {
  const say = useSayLong(id);
  const [note, setNote] = useState("");
  return (
    <div className="space-y-2 rounded-lg border bg-wash-warn p-3">
      <div className="flex flex-wrap gap-2">
        <label htmlFor="long-note" className="sr-only">
          A note for the person who asked
        </label>
        <input
          id="long-note"
          type="text"
          maxLength={500}
          value={note}
          onChange={(e) => setNote(e.target.value)}
          placeholder="A note for the person who asked (optional)"
          className="min-w-0 flex-1 rounded-lg border bg-background px-3 py-2 placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
        />
        <Button type="button" disabled={say.isPending} onClick={() => say.mutate({ decision: "approve", note })}>
          Approve
        </Button>
        <Button type="button" variant="outline" disabled={say.isPending} onClick={() => say.mutate({ decision: "reject", note })}>
          Reject
        </Button>
      </div>
      <Refusal text={say.data && !say.data.ok ? say.data.message : ""} />
    </div>
  );
}
