// The ticket system did not answer after a person's yes. The yes is kept, and an approver can send the same
// yes again: the service then starts the run once more, two minutes after the last try at the earliest.
import { useState } from "react";
import { RotateCw } from "lucide-react";
import { Button } from "@agentic/console-kit/button";
import { decideCase, type Case, type Decision } from "@/api/tower";
import { useAuth } from "@/auth/AuthProvider";
import { whyNot, useDecision } from "./useDecision";
import { useClock } from "./useTower";

/** RUN_AGAIN_AFTER in agents/action/desk.py. */
const AGAIN_MS = 120_000;

/** Seconds until the yes may be sent again; 0 when it may be sent now. */
function useWait(since: number): number {
  const now = useClock(true);
  const left = Math.min(AGAIN_MS, since + AGAIN_MS - now); // the clock ticks once a second, so it may be behind
  return Math.max(0, Math.ceil(left / 1000));
}

/** The button that sends the kept yes again. `failed`: the last try is known to have failed. */
export function SendAgain({ one, decision, failed }: { one: Case; decision: Decision; failed: boolean }) {
  const auth = useAuth();
  const [sentAt, setSentAt] = useState(0);
  const wait = useWait(Math.max(Date.parse(decision.at), sentAt));
  const { mutate, isPending, data } = useDecision(one.id);
  if (!failed && wait > 0) return null; // the ticket tool is still trying
  const sendAgain = () => {
    const { decision: yes, reason, edited_title, edited_body } = decision;
    setSentAt(Date.now());
    mutate(() => decideCase(one.id, { decision: yes, reason, edited_title, edited_body }));
  };
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
      {whyNot(auth, !!one.replay_run) ? (
        <p>An approver can send the yes again.</p>
      ) : (
        <Button type="button" className="h-11 px-5 text-base" disabled={isPending || wait > 0} onClick={sendAgain}>
          <RotateCw aria-hidden /> Send the yes again{wait > 0 ? ` in ${wait} s` : ""}
        </Button>
      )}
      <p role="status" className="text-ink2">{sentAt ? "Sent again. The ticket tool tries once more." : ""}</p>
      {data && !data.ok ? <p role="alert" className="text-bad">{data.message}</p> : null}
    </div>
  );
}
