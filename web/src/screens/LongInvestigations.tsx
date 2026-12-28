import { Link, useParams } from "react-router";
import { Search } from "lucide-react";
import { Button } from "@agentic/console-kit/button";
import { StatusPill } from "@agentic/console-kit/status-pill";
import { type LongJob, useDeleteCase, useLongJobs, useMyCases } from "@/api/long";
import { JobView } from "./long/JobView";
import { STATUS } from "./long/words";
import { when } from "./Reports";
import { SignedInOnly, WorkspaceHeader } from "./Workspace";

/** Long investigations (ADR-0049): come back to one, read its answer, stop it. They start under a quick
 *  investigation that stopped at a limit (long/ContinueLong.tsx). */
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
          When a quick investigation runs out of time, you can continue it here. Agents look up one possible cause after another until one part explains the
          change, or nothing new turns up. Code checks every number. You can close this page; the work goes on.
        </p>
        {list.data && !list.data.ok ? <p role="alert" className="mt-4 text-sm">{list.data.message}</p> : null}
        <JobList title="Yours" jobs={jobs?.jobs ?? []} open={id} />
        {jobs && !jobs.jobs?.length ? (
          <p className="mt-4 text-sm text-muted-foreground">
            You have none yet. <Link to="/investigate" className="text-primary underline">Ask why a number changed</Link>.
          </p>
        ) : null}
        {id ? <JobView key={id} id={id} /> : null}
      </section>
      <MyCases />
    </div>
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
        Where a long investigation found the change. A later question that is close looks at this part first, on that day's numbers. No figure is kept. People who may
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
