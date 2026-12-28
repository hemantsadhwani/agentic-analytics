import { Link, useNavigate } from "react-router";
import { Button } from "@agentic/console-kit/button";
import type { RunSnapshot } from "@/agui/run";
import { useStartLong } from "@/api/long";
import { useAuth } from "@/auth/AuthProvider";
import { useConfig } from "@/config";
import { lastPlan } from "../investigate/board";

/** Under a quick investigation that stopped at a limit: one click asks the same question as a long one
 *  (ADR-0049). Every investigation starts quick, so nobody has to choose beforehand. Nothing when the
 *  quick one finished, when nobody is signed in, or while long investigations are off. */
export function ContinueLong({ run }: { run: RunSnapshot }) {
  const question = run.state?.question ?? "";
  if (!question || run.status === "running" || lastPlan(run.state)?.status !== "partial") return null;
  return <Offer question={question} />;
}

function Offer({ question }: { question: string }) {
  const signedIn = useAuth().status === "in";
  const on = useConfig().data?.longInvestigations === true;
  const start = useStartLong();
  const navigate = useNavigate();
  if (!on || !signedIn) return null;
  const refused = start.data && !start.data.ok ? start.data : null;
  const go = () => start.mutate({ question }, { onSuccess: (r) => (r.ok ? navigate(`/long/${encodeURIComponent(r.body.id)}`) : undefined) });
  return (
    <section aria-label="Continue as a long investigation" className="mt-3 space-y-2 rounded-lg border bg-card p-3 text-sm">
      <p>This one stopped at a limit. A long investigation has more rounds, and it goes on when you close the page.</p>
      <Button type="button" size="sm" disabled={start.isPending} onClick={go}>
        {start.isPending ? "Starting…" : "Continue as a long investigation"}
      </Button>
      {refused ? (
        <p role="alert">
          {refused.message}{" "}
          {refused.job ? (
            <Link to={`/long/${encodeURIComponent(refused.job)}`} className="text-primary underline">
              Open it
            </Link>
          ) : null}
        </p>
      ) : null}
    </section>
  );
}
