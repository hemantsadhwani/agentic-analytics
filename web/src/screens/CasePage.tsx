import { Link, useParams } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { getBoard, getCase, towerKeys } from "@/api/tower";
import { Loaded } from "@/components/Loaded";
import { Page } from "@/components/Page";

/** One case, from what the watcher saw to the outcome of its ticket. */
export function CasePage() {
  const { id = "" } = useParams();
  const one = useQuery({ queryKey: towerKeys.case(id), queryFn: () => getCase(id) });
  const board = useQuery({ queryKey: towerKeys.board(id), queryFn: () => getBoard(id) });
  const title = one.data?.ok ? one.data.body.title : "Case";
  return (
    <Page title={title} intro={<Link to="/cases" className="text-primary underline">All cases</Link>}>
      <Loaded query={one} what="the case">
        {(found) => (found.finding ? <p>{found.finding.sentences.join(" ")}</p> : <p>The investigation has not finished yet.</p>)}
      </Loaded>
      <Loaded query={board} what="the board">
        {(now) => (
          <ol aria-label="The steps" className="divide-y rounded-lg border">
            {now.rows.map((row) => (
              <li key={row.step + row.specialist} className="px-3 py-2 text-sm">
                {row.label}: {row.state}
              </li>
            ))}
          </ol>
        )}
      </Loaded>
    </Page>
  );
}
