import { Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { getApprovals, getAudit, towerKeys } from "@/api/tower";
import { Loaded } from "@/components/Loaded";
import { Page } from "@/components/Page";
import { AuditTable } from "@/oversight/AuditTable";
import { WaitingTicket } from "@/oversight/WaitingTicket";
import { SignedInOnly } from "./Workspace";

const PROMISE = "Nothing leaves the system without a yes from a named person.";

/** What waits for a person, and every decision so far. Signed in only. */
export function Approvals() {
  return (
    <SignedInOnly what="Approvals" why={`${PROMISE} Sign in to see what waits, and who decided what, when and why.`}>
      <Page title="Approvals" intro={`${PROMISE} Agents propose, code checks the rules, a person decides.`}>
        <Waiting />
        <AuditTrail />
      </Page>
    </SignedInOnly>
  );
}

const useAudit = () => useQuery({ queryKey: towerKeys.audit, queryFn: getAudit });

/** The cases that an approver said yes to. One that still waits here has a yes that opened no ticket. */
function useSaidYes(): Set<string> {
  const audit = useAudit().data;
  const yes = audit?.ok ? audit.body.rows.filter((row) => row.about === "case" && (row.decision === "approve" || row.decision === "edit")) : [];
  return new Set(yes.map((row) => row.id));
}

function Waiting() {
  const waiting = useQuery({ queryKey: towerKeys.approvals, queryFn: getApprovals });
  const saidYes = useSaidYes();
  return (
    <section aria-labelledby="waiting-h" className="space-y-3">
      <h2 id="waiting-h" className="text-lg font-semibold">Waiting for a person</h2>
      <Loaded query={waiting} what="what waits" empty={(list) => (list.actions.length ? null : "Nothing waits for a person.")}>
        {(list) => (
          <ul className="space-y-3">
            {list.actions.map((one) => <WaitingTicket key={one.case_id} waiting={one} yesKept={saidYes.has(one.case_id)} />)}
          </ul>
        )}
      </Loaded>
      <p className="text-sm">
        Report drafts wait in their own list: <Link to="/reports" className="text-primary underline">review the reports</Link>.
      </p>
    </section>
  );
}

function AuditTrail() {
  const audit = useAudit();
  return (
    <section aria-labelledby="audit-h" className="space-y-3">
      <h2 id="audit-h" className="text-lg font-semibold">Audit trail: every decision</h2>
      <Loaded query={audit} what="the decisions" empty={(list) => (list.rows.length ? null : "Nobody has decided anything yet.")}>
        {(list) => <AuditTable rows={list.rows} labelledBy="audit-h" />}
      </Loaded>
    </section>
  );
}
