// The one place where a person decides: approve, approve with other words, or reject. Only a
// signed-in approver can press; anybody else reads who may.
import { useState } from "react";
import { Check, Pencil, X } from "lucide-react";
import { Button } from "@agentic/console-kit/button";
import { decideCase, dismissCase, type Case, type CaseDecision, type ProposedAction } from "@/api/tower";
import { useAuth } from "@/auth/AuthProvider";
import { EditForm, RejectForm } from "./DecideForms";
import { useDecision, whyNot } from "./useDecision";

const TALL = "h-11 px-5 text-base";

/** The form that is open, if any. */
export type OpenForm = "edit" | "reject" | null;
type Props = { one: Case; action: ProposedAction; form: OpenForm; onForm: (form: OpenForm) => void };

/** The three choices, and the form that two of them open. */
export function Decide({ one, action, form, onForm }: Props) {
  const auth = useAuth();
  const [cameBack, setCameBack] = useState(false); // from a form: the keyboard goes on at the choices
  const { mutate, isPending, data } = useDecision(one.id);
  const no = whyNot(auth, !!one.replay_run);
  const send = (decision: CaseDecision) => mutate(() => decideCase(one.id, decision));
  const closed = no !== null || isPending;
  const back = () => {
    onForm(null);
    setCameBack(true);
  };
  return (
    <div className="space-y-2.5">
      {no ? <p id="who-decides" className="rounded-lg bg-wash-warn px-3 py-2">{no}</p> : null}
      {form === "edit" ? <EditForm action={action} busy={isPending} onSend={send} onBack={back} /> : null}
      {form === "reject" ? <RejectForm busy={isPending} onSend={send} onBack={back} /> : null}
      {form === null ? (
        <div role="group" aria-label="Your decision" aria-describedby={no ? "who-decides" : undefined} className="flex flex-wrap items-center gap-3">
          <Button type="button" className={TALL} disabled={closed} onClick={() => send({ decision: "approve" })}>
            <Check aria-hidden /> Approve
          </Button>
          <Button type="button" variant="outline" className={TALL} disabled={closed} autoFocus={cameBack} onClick={() => onForm("edit")}>
            <Pencil aria-hidden /> Edit
          </Button>
          <Button type="button" variant="outline" className={TALL} disabled={closed} onClick={() => onForm("reject")}>
            <X aria-hidden /> Reject
          </Button>
          {no ? null : (
            <Button type="button" variant="link" className="h-11" disabled={closed} onClick={() => mutate(() => dismissCase(one.id))}>
              This is no real change: close the case
            </Button>
          )}
        </div>
      ) : null}
      {isPending ? <p role="status">Sending your decision…</p> : null}
      {data && !data.ok ? <p role="alert" className="text-bad">{data.message}</p> : null}
    </div>
  );
}
