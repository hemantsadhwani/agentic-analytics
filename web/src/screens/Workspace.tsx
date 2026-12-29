import { useEffect } from "react";
import { useAuth } from "@/auth/AuthProvider";
import { useReports, useThreads } from "@/api/queries";
import { SignInButtons } from "@/components/Layout";

/** Signed-in screens show this when nobody is signed in (no redirect: the address stays). `why`: what
 *  signing in is good for on this screen; without it, the words for chat and reports. */
export function SignedInOnly({ what, why, children }: { what: string; why?: string; children: React.ReactNode }) {
  const a = useAuth();
  if (a.status === "in") return <>{children}</>;
  return (
    <section className="mx-auto max-w-3xl px-6 py-16 text-center">
      <h1 className="text-2xl font-bold">{what}</h1>
      {a.status === "loading" ? (
        <p className="mt-3 text-muted-foreground">Checking your sign-in…</p>
      ) : a.status === "off" ? (
        <p className="mt-3 text-muted-foreground">Sign-in is not set up on this site. The public question box is on the Ask page.</p>
      ) : (
        <>
          <p className="mt-3 text-muted-foreground">
            {why ?? "Sign in to use your own chat, memory and reports."} {a.google ? "We keep your first name, not your e-mail, on shared pages." : "For invited users."}
          </p>
          <div className="mt-5 flex flex-wrap items-center justify-center gap-3">
            <SignInButtons hero />
          </div>
        </>
      )}
    </section>
  );
}

function greeting(name: string, hour = new Date().getHours()) {
  const part = hour < 12 ? "Good morning" : hour < 17 ? "Good afternoon" : "Good evening";
  return part + (/^(a Google user|you)$/.test(name) ? "" : `, ${name}`);
}

/** "Your workspace": greeting, role, and the four counts web.js showed. The counts are list
 *  lengths of what the API returned (threads, runs, runs paused, runs approved). */
export function WorkspaceHeader() {
  const a = useAuth();
  const threads = useThreads(a.status === "in");
  const reports = useReports(a.status === "in");
  const you = reports.data?.you;
  const { setServerName } = a;
  useEffect(() => {
    if (you) setServerName(you); // a Google user's first name, from the server
  }, [you, setServerName]);
  const rs = reports.data?.reports ?? [];
  const kpis: [string, number, string][] = [
    ["Your threads", threads.data?.length ?? 0, ""],
    ["Report runs", rs.length, ""],
    ["Waiting for an approver", rs.filter((r) => r.status === "paused").length, "text-warning"],
    ["Published", rs.filter((r) => r.status === "approved").length, "text-good"],
  ];
  return (
    <section aria-label="Your workspace" className="mx-auto max-w-6xl px-6 pt-8">
      <div className="flex flex-wrap items-end justify-between gap-6 rounded-2xl border bg-card p-5">
        <div>
          <p className="text-xs font-semibold tracking-wider text-primary uppercase">Your workspace</p>
          <h1 className="text-2xl font-bold">{greeting(a.name)}</h1>
          <p className="text-sm text-ink2">
            {a.approver
              ? "You are an approver: you can publish or reject reports that someone else started."
              : "You can ask questions and start report runs. An approver publishes them."}
          </p>
        </div>
        <ul aria-label="Your numbers" className="flex flex-wrap gap-6">
          {kpis.map(([label, n, cls]) => (
            <li key={label} className="text-center">
              <b className={`block text-2xl ${cls}`}>{n}</b>
              <span className="text-xs text-muted-foreground">{label}</span>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
