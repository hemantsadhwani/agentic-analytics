import { Link, useParams } from "react-router";
import { Page } from "@/components/Page";
import { CaseView } from "@/tower/CaseView";
import { Drawing } from "@/tower/Drawing";
import { partStates } from "@/tower/parts";
import { useBoard, useCase } from "@/tower/useTower";

/** One case at its own address, so a link from a ticket lands on it. The same view as on the control room. */
export function CasePage() {
  const { id = "" } = useParams();
  const caseQuery = useCase(id);
  const boardQuery = useBoard(id);
  const one = caseQuery.data?.ok ? caseQuery.data.body : null;
  const board = boardQuery.data?.ok ? boardQuery.data.body : null;
  const refused = caseQuery.data?.ok === false;
  return (
    <Page title={one?.title ?? "Case"} intro={<Link to="/cases" className="text-primary underline">All cases</Link>}>
      {one ? <Drawing states={partStates(one, board)} /> : null}
      <div>
        <CaseView caseQuery={caseQuery} boardQuery={boardQuery} />
        {refused ? <p className="mt-2 text-sm text-muted-foreground">A replay case is shown only to whoever started it, and for 7 days.</p> : null}
      </div>
    </Page>
  );
}
