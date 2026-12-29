import { Link, useParams } from "react-router";
import { useAuth } from "@/auth/AuthProvider";
import { SignInButtons } from "@/components/Layout";
import { Page } from "@/components/Page";
import { CaseView } from "@/tower/CaseView";
import { Drawing } from "@/tower/Drawing";
import { partStates } from "@/tower/parts";
import { useCaseWithBoard } from "@/tower/useTower";

/** Why a case may not be here. A link in a ticket often opens in a new tab, where nobody is signed in yet. */
function WhoseCase() {
  const signedOut = useAuth().status === "out";
  return (
    <div className="mt-2 space-y-3 text-sm text-muted-foreground">
      <p>A replay case is shown only to whoever started it, and for 7 days.{signedOut ? " If you started it while you were signed in, sign in to see it." : ""}</p>
      <div className="flex flex-wrap items-center gap-3"><SignInButtons /></div>
    </div>
  );
}

/** One case at its own address, so a link from a ticket lands on it. The same view as on the control room. */
export function CasePage() {
  const { id = "" } = useParams();
  const { caseQuery, boardQuery } = useCaseWithBoard(id);
  const one = caseQuery.data?.ok ? caseQuery.data.body : null;
  const board = boardQuery.data?.ok ? boardQuery.data.body : null;
  const refused = caseQuery.data?.ok === false;
  return (
    <Page title={one?.title ?? "Case"} intro={<Link to="/cases" className="text-primary underline">All cases</Link>}>
      {one ? <Drawing states={partStates(one, board)} /> : null}
      <div>
        <CaseView caseQuery={caseQuery} boardQuery={boardQuery} />
        {refused ? <WhoseCase /> : null}
      </div>
    </Page>
  );
}
