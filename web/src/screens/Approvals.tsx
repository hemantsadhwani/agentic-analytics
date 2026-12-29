import { Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { getApprovals, getAudit, towerKeys } from "@/api/tower";
import { Loaded } from "@/components/Loaded";
import { Page } from "@/components/Page";
import { SignedInOnly } from "./Workspace";

/** What waits for a person, and every decision so far. Signed in only. */
export function Approvals() {
  return (
    <SignedInOnly what="Approvals">
      <Lists />
    </SignedInOnly>
  );
}

function Lists() {
  const waiting = useQuery({ queryKey: towerKeys.approvals, queryFn: getApprovals });
  const audit = useQuery({ queryKey: towerKeys.audit, queryFn: getAudit });
  return (
    <Page title="Approvals" intro={<>Nothing leaves the product without a person's yes. Report drafts wait on the <Link to="/reports" className="text-primary underline">Reports</Link> page.</>}>
      <section aria-labelledby="waiting-h" className="space-y-2">
        <h2 id="waiting-h" className="text-lg font-semibold">Waiting for a person</h2>
        <Loaded query={waiting} what="what waits" empty={(list) => (list.actions.length ? null : "Nothing waits for a person.")}>
          {(list) => (
            <ul className="divide-y rounded-lg border">
              {list.actions.map((one) => (
                <li key={one.case_id} className="px-3 py-2 text-sm">
                  <Link to={`/cases/${encodeURIComponent(one.case_id)}`} className="text-primary underline-offset-2 hover:underline">
                    {one.title}
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </Loaded>
      </section>
      <section aria-labelledby="audit-h" className="space-y-2">
        <h2 id="audit-h" className="text-lg font-semibold">Every decision</h2>
        <Loaded query={audit} what="the decisions" empty={(list) => (list.rows.length ? null : "Nobody has decided anything yet.")}>
          {(list) => (
            <ul className="divide-y rounded-lg border">
              {list.rows.map((row) => (
                <li key={row.at + row.id + row.decision} className="px-3 py-2 text-sm">
                  {row.who}: {row.decision}, {row.title}
                </li>
              ))}
            </ul>
          )}
        </Loaded>
      </section>
    </Page>
  );
}
