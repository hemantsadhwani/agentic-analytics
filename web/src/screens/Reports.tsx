import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { FileText } from "lucide-react";
import { useDecision, useReport, useReports, useStartRun } from "@/api/queries";
import type { ReportRun } from "@/api/views";
import { useAuth } from "@/auth/AuthProvider";
import { formatNumber } from "@/blocks/format";
import { TONE } from "@/blocks/labels";
import { Avatar } from "@/components/Layout";
import { StatusPill } from "@/components/StatusPill";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { cn } from "@/lib/utils";
import { SignedInOnly, WorkspaceHeader } from "./Workspace";

export const LABEL: Record<string, string> = {
  queued: "Queued",
  running: "Drafting",
  paused: "Waiting for an approver",
  approved: "Published",
  rejected: "Rejected",
  failed: "Failed",
  stopped: "Stopped",
};

const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
/** "5 Dec 2026, 13:21" in UTC, as the column says (web.js `when`). */
export function when(iso: string) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const two = (n: number) => String(n).padStart(2, "0");
  return `${d.getUTCDate()} ${MON[d.getUTCMonth()]} ${d.getUTCFullYear()}, ${two(d.getUTCHours())}:${two(d.getUTCMinutes())}`;
}

function Person({ name }: { name: string }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <Avatar name={name} small />
      <span>{name}</span>
    </span>
  );
}

export function Reports() {
  return (
    <SignedInOnly what="Reports">
      <WorkspaceHeader />
      <ReportsPanel />
    </SignedInOnly>
  );
}

function ReportsPanel() {
  const { id } = useParams();
  const navigate = useNavigate();
  const list = useReports(true);
  const start = useStartRun();
  const [skill, setSkill] = useState("");
  const [msg, setMsg] = useState("");
  const skills = list.data?.skills ?? [];
  const chosen = skill || skills[0] || "";

  return (
    <div className="mx-auto max-w-6xl px-6 py-8">
      <section aria-labelledby="rep-h" className="rounded-2xl border bg-card p-5">
        <h2 id="rep-h" className="flex items-center gap-2 text-xl font-bold">
          <FileText aria-hidden className="size-5 text-primary" /> Reports
        </h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Anyone signed in may start a run. It drafts each section, checks every number, and stops at the gate. Only an approver can publish or reject it, and not the person who started it (the four-eyes rule). The server checks this again on every click.
        </p>
        <ol aria-label="How a report run works" className="mt-4 grid gap-2 text-sm sm:grid-cols-4">
          {["Drafts each section", "Code checks every number", "Stops at the gate", "An approver publishes or rejects"].map((s, i) => (
            <li key={s} className={cn("flex items-center gap-2 rounded-lg border px-3 py-2", i === 3 && "border-good/40 bg-wash-good")}>
              <span aria-hidden className="grid size-6 place-items-center rounded-full bg-accent text-xs font-bold text-accent-foreground">
                {i + 1}
              </span>
              {s}
            </li>
          ))}
        </ol>

        <form
          className="mt-4 flex flex-wrap gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            setMsg("Starting…");
            start.mutate(chosen, {
              onSuccess: (r) => {
                if (r.ok) {
                  setMsg("Queued. A report takes about a minute: it drafts each section, then checks every number.");
                  if (r.thread) navigate(`/reports/${encodeURIComponent(r.thread)}`);
                } else setMsg(r.message);
              },
              onError: () => setMsg(""),
            });
          }}
        >
          <label htmlFor="skill" className="sr-only">
            Report
          </label>
          <select
            id="skill"
            value={chosen}
            onChange={(e) => setSkill(e.target.value)}
            className="rounded-lg border bg-background px-3 py-2 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
          >
            {skills.map((s) => (
              <option key={s}>{s}</option>
            ))}
          </select>
          <Button type="submit" disabled={!chosen || start.isPending}>
            Start a report run
          </Button>
        </form>
        <p className="mt-2 text-sm text-muted-foreground" role="status">
          {msg}
        </p>

        {list.data?.reports.length ? (
          <div className="mt-4 overflow-x-auto rounded-lg border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead scope="col">Run</TableHead>
                  <TableHead scope="col">Status</TableHead>
                  <TableHead scope="col">Started by</TableHead>
                  <TableHead scope="col">Started at (UTC)</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {list.data.reports.map((r) => (
                  <TableRow key={r.thread} className={cn(r.thread === id && "bg-accent/60")} aria-current={r.thread === id ? "true" : undefined}>
                    <TableCell>
                      <Link to={`/reports/${encodeURIComponent(r.thread)}`} className="font-mono text-sm text-primary underline-offset-2 hover:underline">
                        {r.thread}
                      </Link>
                    </TableCell>
                    <TableCell>
                      <StatusPill tone={TONE[r.status] ?? "neutral"}>{LABEL[r.status] ?? r.status}</StatusPill>
                    </TableCell>
                    <TableCell>
                      <Person name={r.mine ? "you" : r.startedBy} />
                    </TableCell>
                    <TableCell className="tabular-nums" title={r.startedAt}>
                      {when(r.startedAt)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        ) : null}

        {id ? <RunView id={id} /> : null}
      </section>
    </div>
  );
}

function RunView({ id }: { id: string }) {
  const q = useReport(id);
  if (q.isPending) return <p className="mt-4 text-sm text-muted-foreground">Loading the run…</p>;
  const d = q.data;
  if (!d) return null;
  if (!d.ok) return <p className="mt-4 text-sm">{d.message}</p>;
  const r = d.run;
  const s = r.summary;
  return (
    <article aria-live="polite" aria-label={`Report run ${r.thread}`} className="mt-6 space-y-3 rounded-xl border p-4">
      <header className="flex flex-wrap items-center gap-2">
        <StatusPill tone={TONE[r.status] ?? "neutral"}>{LABEL[r.status] ?? r.status}</StatusPill>
        <span className="text-sm text-muted-foreground">
          {r.skill} · started by {r.mine ? "you" : r.startedBy}
        </span>
      </header>
      {s ? (
        <p className="text-sm text-muted-foreground">
          {formatNumber(s.sections)} sections · {formatNumber(s.numbersChecked)} numbers checked · {formatNumber(s.unverified)} unverified ·{" "}
          {formatNumber(s.llmCalls)} model calls · ${formatNumber(s.usd ?? 0)}
        </p>
      ) : null}
      {r.error ? <p className="text-sm">Why: {r.error}</p> : null}
      {r.decidedBy ? <p className="text-sm">Decided by {r.decidedBy}</p> : null}
      {r.status === "paused" ? <Gate run={r} /> : null}
      {r.html ? (
        // The report page in a sandboxed frame: scripts run, but in an opaque origin, so it
        // cannot read this page or its tokens (no allow-same-origin), exactly as before.
        <iframe title="Report page" sandbox="allow-scripts" srcDoc={r.html} className="h-[70vh] w-full rounded-lg border bg-white" />
      ) : null}
      {r.status === "queued" || r.status === "running" ? <p className="text-sm text-muted-foreground">Checking again in 5 seconds…</p> : null}
    </article>
  );
}

/** The approval gate. Who sees the buttons comes from the token's groups, for display only;
 *  the server checks the role and the four-eyes rule on every click and its refusal is shown. */
function Gate({ run }: { run: ReportRun }) {
  const a = useAuth();
  const decide = useDecision(run.thread);
  const [note, setNote] = useState("");
  const [refusal, setRefusal] = useState("");
  if (!a.approver) {
    return <p className="rounded-lg border bg-wash-warn p-3 text-sm">Only an approver can publish or reject this report.</p>;
  }
  const go = (decision: "approve" | "reject") => {
    setRefusal("");
    decide.mutate({ decision, note }, { onSuccess: (res) => (res.ok ? undefined : setRefusal(res.message)) });
  };
  return (
    <div className="space-y-2 rounded-lg border bg-wash-warn p-3">
      <div className="flex flex-wrap gap-2">
        <label htmlFor="gate-note" className="sr-only">
          A note for the audit
        </label>
        <input
          id="gate-note"
          type="text"
          maxLength={500}
          value={note}
          onChange={(e) => setNote(e.target.value)}
          placeholder="A note for the audit (optional)"
          className="min-w-0 flex-1 rounded-lg border bg-background px-3 py-2 placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
        />
        <Button type="button" disabled={decide.isPending} onClick={() => go("approve")}>
          Approve and publish
        </Button>
        <Button type="button" variant="outline" disabled={decide.isPending} onClick={() => go("reject")}>
          Reject
        </Button>
      </div>
      {refusal ? (
        <p role="alert" className="text-sm font-medium text-bad">
          {refusal}
        </p>
      ) : null}
    </div>
  );
}
