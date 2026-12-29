import { Link, useParams } from "react-router";
import { Page } from "@/components/Page";
import { CaseView } from "@/tower/CaseView";
import { Drawing } from "@/tower/Drawing";
import { partStates } from "@/tower/parts";
import { useCase } from "@/tower/useTower";

/** One case at its own address, so a link from a ticket lands on it. The same view as on the control room. */
export function CasePage() {
  const { id = "" } = useParams();
  const query = useCase(id);
  const one = query.data?.ok ? query.data.body : null;
  return (
    <Page title={one?.title ?? "Case"} intro={<Link to="/cases" className="text-primary underline">All cases</Link>}>
      {one ? <Drawing states={partStates(one)} /> : null}
      <div>
        <CaseView id={id} query={query} />
      </div>
    </Page>
  );
}
