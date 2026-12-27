import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { Search } from "lucide-react";
import { Button } from "@agentic/console-kit/button";
import { StatusPill } from "@agentic/console-kit/status-pill";
import { type LongJob, type Option, useDeleteCase, useLongJobs, useMyCases, useStartLong } from "@/api/long";
import { JobView } from "./long/JobView";
import { STATUS } from "./long/words";
import { when } from "./Reports";
import { SignedInOnly, WorkspaceHeader } from "./Workspace";

/** Long investigations (ADR-0049): start one, come back to it, approve one. */
export function LongInvestigations() {
  return (
    <SignedInOnly what="Long investigations">
      <WorkspaceHeader />
      <Panel />
    </SignedInOnly>
  );
}

function Panel() {
  const { id } = useParams();
  const list = useLongJobs();
  const jobs = list.data?.ok ? list.data.body : null;
  return (
    <div className="mx-auto max-w-6xl px-6 py-8">
      <section aria-labelledby="long-h" className="rounded-2xl border bg-card p-5">
        <h2 id="long-h" className="flex items-center gap-2 text-xl font-bold">
          <Search aria-hidden className="size-5 text-primary" /> Long investigations
        </h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Ask why a number changed. Agents test one split after another until one part explains it, or nothing new turns up. Code checks every number. An approver then
          approves the answer. You can close this page; the work goes on.
        </p>
        <StartForm />
        {list.data && !list.data.ok ? <p role="alert" className="mt-4 text-sm">{list.data.message}</p> : null}
        <JobList title="Waiting for your decision" jobs={jobs?.to_decide ?? []} open={id} />
        <JobList title="Yours" jobs={jobs?.jobs ?? []} open={id} />
        {jobs && !jobs.jobs?.length && !jobs.to_decide?.length ? <p className="mt-4 text-sm text-muted-foreground">You have not started one yet.</p> : null}
        {id ? <JobView key={id} id={id} /> : null}
      </section>
      <MyCases />
    </div>
  );
}

function StartForm() {
  const start = useStartLong();
  const navigate = useNavigate();
  const [question, setQuestion] = useState("");
  const go = (ask: { question: string; metric?: string }) => {
    setQuestion(ask.question);
    start.mutate(ask, { onSuccess: (r) => (r.ok ? navigate(`/long/${encodeURIComponent(r.body.id)}`) : undefined) });
  };
  const refused = start.data && !start.data.ok ? start.data : null;
  const choose = (o: Option) => go(o.metric ? { question, metric: o.metric } : { question: o.rephrase ?? question });
  return (
    <>
      <form
        className="mt-4 flex flex-wrap gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          go({ question });
        }}
      >
        <label htmlFor="long-q" className="sr-only">
          Your question
        </label>
        <input
          id="long-q"
          type="text"
          value={question}
          maxLength={300}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="Why did total units of Components grow in January 2013?"
          className="min-w-0 flex-1 rounded-lg border bg-background px-3 py-2 placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
        />
        <Button type="submit" disabled={!question.trim() || start.isPending}>
          {start.isPending ? "Starting…" : "Start"}
        </Button>
      </form>
      {refused ? (
        <div role="alert" className="mt-2 space-y-2 text-sm">
          <p>
            {refused.message}{" "}
            {refused.job ? (
              <Link to={`/long/${encodeURIComponent(refused.job)}`} className="text-primary underline">
                Open it
              </Link>
            ) : null}
          </p>
          <div className="flex flex-wrap gap-2">
            {refused.options.map((o) => (
              <Button key={o.label} type="button" size="sm" variant="outline" onClick={() => choose(o)}>
                {o.label}
              </Button>
            ))}
          </div>
        </div>
      ) : null}
    </>
  );
}

function JobList({ title, jobs, open }: { title: string; jobs: LongJob[]; open?: string }) {
  if (!jobs.length) return null;
  return (
    <section aria-label={title} className="mt-5">
      <h3 className="text-sm font-semibold">{title}</h3>
      <ul className="mt-2 divide-y rounded-lg border">
        {jobs.map((job) => (
          <li key={job.id} className="flex flex-wrap items-center gap-3 px-3 py-2 text-sm" aria-current={job.id === open ? "true" : undefined}>
            <StatusPill tone={STATUS[job.status].tone}>{STATUS[job.status].label}</StatusPill>
            <Link to={`/long/${encodeURIComponent(job.id)}`} className="text-primary underline-offset-2 hover:underline">
              {job.question}
            </Link>
            <span className="text-muted-foreground tabular-nums">{when(job.asked_at)} UTC</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function MyCases() {
  const list = useMyCases();
  const remove = useDeleteCase();
  const cases = list.data?.ok ? (list.data.body.cases ?? []) : [];
  if (!cases.length) return null;
  return (
    <section aria-labelledby="cases-h" className="mt-6 rounded-2xl border bg-card p-5">
      <h2 id="cases-h" className="text-lg font-bold">
        Past cases from you
      </h2>
      <p className="mt-1 text-sm text-muted-foreground">
        Where an approved investigation found the change. A later question that is close tests this part first, on that day's numbers. No figure is kept. People who may
        read the same data can see it.
      </p>
      <ul className="mt-3 divide-y rounded-lg border">
        {cases.map((c) => (
          <li key={c.id} className="flex flex-wrap items-center gap-3 px-3 py-2 text-sm">
            <span className="min-w-0 flex-1">
              {c.question} <span className="text-muted-foreground">→ {c.place} · until {when(c.expires_at)} UTC</span>
            </span>
            <Button type="button" size="sm" variant="outline" disabled={remove.isPending} aria-label={`Delete the past case: ${c.question}`} onClick={() => remove.mutate(c.id)}>
              Delete
            </Button>
          </li>
        ))}
      </ul>
    </section>
  );
}
